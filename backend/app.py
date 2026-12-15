"""RailSlot: fictional railway booking demo, no real payments or railway integration."""
import os, time, uuid, hashlib, hmac, secrets
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
from typing import Annotated
import jwt
from fastapi import FastAPI, Depends, HTTPException, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, String, Integer, DateTime, ForeignKey, UniqueConstraint, select, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker, Session

DB_URL=os.getenv('DATABASE_URL','sqlite:///./railslot-local.db')
SECRET=os.getenv('JWT_SECRET','local-test-only-not-for-deployment')
HOLD_SECONDS=int(os.getenv('HOLD_SECONDS','120'))
QUEUE_SECONDS=int(os.getenv('QUEUE_SECONDS','90'))
QUEUE_CAPACITY=int(os.getenv('QUEUE_CAPACITY','5'))

def now(): return datetime.now(timezone.utc).replace(tzinfo=None)
def iso(t): return t.isoformat()+'Z' if t else None

def make_engine(url):
    return create_engine(url, pool_pre_ping=True, **({'connect_args':{'check_same_thread':False}} if url.startswith('sqlite') else {'isolation_level':'READ COMMITTED'}))
engine=make_engine(DB_URL)
SessionLocal=sessionmaker(engine, expire_on_commit=False)
class Base(DeclarativeBase): pass
class User(Base):
    __tablename__='users'
    id: Mapped[int]=mapped_column(primary_key=True)
    email: Mapped[str]=mapped_column(String(160),unique=True)
    name: Mapped[str]=mapped_column(String(80))
    password: Mapped[str]=mapped_column(String(160))
class Trip(Base):
    __tablename__='trips'
    id: Mapped[int]=mapped_column(primary_key=True)
    code: Mapped[str]=mapped_column(String(12))
    name: Mapped[str]=mapped_column(String(80))
    origin: Mapped[str]=mapped_column(String(50))
    destination: Mapped[str]=mapped_column(String(50))
    departure: Mapped[datetime]=mapped_column(DateTime)
    arrival: Mapped[datetime]=mapped_column(DateTime)
    fare: Mapped[int]=mapped_column(Integer) # INR whole rupees; no payment
    __table_args__=(UniqueConstraint('code','departure'),)
class Seat(Base):
    __tablename__='seats'
    id: Mapped[int]=mapped_column(primary_key=True)
    trip_id: Mapped[int]=mapped_column(ForeignKey('trips.id'),index=True)
    number: Mapped[str]=mapped_column(String(8))
    state: Mapped[str]=mapped_column(String(12),default='AVAILABLE')
    hold_id: Mapped[str|None]=mapped_column(String(36),unique=True,nullable=True)
    holder_id: Mapped[int|None]=mapped_column(ForeignKey('users.id'),nullable=True)
    expires: Mapped[datetime|None]=mapped_column(DateTime,nullable=True)
    __table_args__=(UniqueConstraint('trip_id','number'),)
class Booking(Base):
    __tablename__='bookings'
    id: Mapped[str]=mapped_column(String(36),primary_key=True)
    hold_id: Mapped[str]=mapped_column(String(36),unique=True)
    user_id: Mapped[int]=mapped_column(ForeignKey('users.id'),index=True)
    seat_id: Mapped[int]=mapped_column(ForeignKey('seats.id'))
    trip_id: Mapped[int]=mapped_column(ForeignKey('trips.id'))
    status: Mapped[str]=mapped_column(String(12),default='CONFIRMED')
    fare: Mapped[int]=mapped_column(Integer)
    created: Mapped[datetime]=mapped_column(DateTime,default=now)

# Redis performs atomic queue admission. MySQL is always the source of truth for seats.
QUEUE_SCRIPT='''
local waiting, active, seen, seq = KEYS[1],KEYS[2],KEYS[3],KEYS[4]
local uid, cap, ttl, join = ARGV[1],tonumber(ARGV[2]),tonumber(ARGV[3]),ARGV[4]
local tm=redis.call('TIME'); local t=tonumber(tm[1])+tonumber(tm[2])/1000000
redis.call('ZREMRANGEBYSCORE',active,'-inf',t)
local stale=redis.call('ZRANGEBYSCORE',seen,'-inf',t-180)
for _,u in ipairs(stale) do redis.call('ZREM',waiting,u); redis.call('ZREM',seen,u) end
local exp=redis.call('ZSCORE',active,uid)
if exp then return {1,0,math.ceil(tonumber(exp)-t)} end
if join=='1' and not redis.call('ZSCORE',waiting,uid) then
  redis.call('ZADD',waiting,redis.call('INCR',seq),uid)
end
if redis.call('ZSCORE',waiting,uid) then redis.call('ZADD',seen,t,uid) end
local free=cap-redis.call('ZCARD',active)
if free>0 then
  local first=redis.call('ZRANGE',waiting,0,free-1)
  for _,u in ipairs(first) do
    redis.call('ZREM',waiting,u); redis.call('ZREM',seen,u); redis.call('ZADD',active,t+ttl,u)
  end
end
exp=redis.call('ZSCORE',active,uid)
if exp then return {1,0,math.ceil(tonumber(exp)-t)} end
local rank=redis.call('ZRANK',waiting,uid)
if rank then return {0,rank+1,0} end
return {-1,0,0}
'''
RATE_SCRIPT='''local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],60) end; return n'''
class RedisGate:
    def __init__(self):
        import redis
        self.r=redis.Redis.from_url(os.getenv('REDIS_URL','redis://localhost:6379/0'),decode_responses=True,socket_connect_timeout=2,socket_timeout=2)
        self.prefix=os.getenv('REDIS_PREFIX','railslot')
    def queue(self,trip,user,join=False):
        p=f'{self.prefix}:trip:{trip}:'
        try: a,b,c=self.r.eval(QUEUE_SCRIPT,4,p+'waiting',p+'active',p+'seen',p+'seq',str(user),QUEUE_CAPACITY,QUEUE_SECONDS,int(join))
        except Exception as e: raise HTTPException(503,'Waiting room unavailable; retry shortly') from e
        return {'status':{1:'ADMITTED',0:'WAITING',-1:'NOT_JOINED'}[a],'position':b,'seconds_left':c}
    def rate(self,user):
        try: n=self.r.eval(RATE_SCRIPT,1,f'{self.prefix}:rate:{user}')
        except Exception as e: raise HTTPException(503,'Rate limiter unavailable') from e
        if n>12: raise HTTPException(429,'Too many reservation attempts; try again in a minute')
    def ping(self): return self.r.ping()
    def catalog(self):
        import json
        try:
            raw=self.r.get(self.prefix+':catalog'); return json.loads(raw) if raw else None
        except Exception: return None
    def cache_catalog(self,data):
        import json
        try: self.r.set(self.prefix+':catalog',json.dumps(data),ex=60)
        except Exception: pass
_gate=None
def gate():
    global _gate
    if _gate is None: _gate=RedisGate()
    return _gate

def seed(db):
    if db.scalar(select(func.count()).select_from(Trip)): return
    base=(now()+timedelta(hours=5,minutes=30)).replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)-timedelta(hours=5,minutes=30)
    routes=[('RS101','Coromandel Link','Chennai','Bengaluru',6,6,480),('RS205','Marina Express','Chennai','Bengaluru',14,6,620),('RS310','Garden City Link','Bengaluru','Chennai',8,6,510),('RS412','Coastal Runner','Chennai','Coimbatore',7,7,440)]
    for day in range(3):
        for code,name,origin,dest,h,duration,fare in routes:
            dep=base+timedelta(days=day,hours=h)
            trip=Trip(code=code,name=name,origin=origin,destination=dest,departure=dep,arrival=dep+timedelta(hours=duration),fare=fare)
            db.add(trip); db.flush()
            for n in range(1,25): db.add(Seat(trip_id=trip.id,number=f'A{n:02}',state='AVAILABLE'))
    db.commit()
@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(engine)
    with SessionLocal() as db: seed(db)
    yield
app=FastAPI(title='RailSlot',version='1.0.0',description='Fictional railway reservation API. No real tickets or payments.',lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=['http://localhost:5174','http://127.0.0.1:5174'],allow_credentials=False,allow_methods=['*'],allow_headers=['*'])
def db_session():
    with SessionLocal() as db: yield db
DB=Annotated[Session,Depends(db_session)]
def hash_password(p):
    salt=secrets.token_hex(16); digest=hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),310000).hex(); return salt+':'+digest
def check_password(p,stored):
    salt,digest=stored.split(':'); return hmac.compare_digest(digest,hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),310000).hex())
bearer=HTTPBearer(auto_error=False)
def current_user(db:DB, credentials:Annotated[HTTPAuthorizationCredentials|None,Depends(bearer)]):
    try:
        if not credentials: raise ValueError()
        payload=jwt.decode(credentials.credentials,SECRET,algorithms=['HS256']); uid=int(payload['sub'])
    except (jwt.PyJWTError,ValueError,KeyError): raise HTTPException(401,'Sign in required')
    if not db.get(User,uid): raise HTTPException(401,'Unknown user')
    return uid
Auth=Annotated[int,Depends(current_user)]
class Register(BaseModel):
    name:str=Field(min_length=1,max_length=80); email:str=Field(min_length=3,max_length=160); password:str=Field(min_length=8,max_length=128)
class Login(BaseModel):
    email:str=Field(min_length=3,max_length=160); password:str=Field(min_length=1,max_length=128)
class HoldRequest(BaseModel): seat_id:int=Field(gt=0)
def token(uid): return jwt.encode({'sub':str(uid),'exp':now().replace(tzinfo=timezone.utc)+timedelta(hours=8)},SECRET,algorithm='HS256')
@app.get('/health')
def health(db:DB):
    db.execute(select(1));
    try: gate().ping()
    except Exception: raise HTTPException(503,'Redis unavailable')
    return {'status':'healthy','database':'connected','redis':'connected'}
@app.post('/auth/register',status_code=201)
def register(body:Register,db:DB):
    from sqlalchemy.exc import IntegrityError
    email=body.email.strip().lower()
    if '@' not in email or not body.name.strip(): raise HTTPException(422,'Valid name and email required')
    u=User(email=email,name=body.name.strip(),password=hash_password(body.password)); db.add(u)
    try: db.commit()
    except IntegrityError: db.rollback(); raise HTTPException(409,'Email already registered')
    return {'token':token(u.id),'name':u.name}
@app.post('/auth/login')
def login(body:Login,db:DB):
    u=db.scalar(select(User).where(User.email==body.email.strip().lower()))
    if not u or not check_password(body.password,u.password): raise HTTPException(401,'Invalid credentials')
    return {'token':token(u.id),'name':u.name}
def trip_json(t): return {'id':t.id,'code':t.code,'name':t.name,'origin':t.origin,'destination':t.destination,'departure':iso(t.departure),'arrival':iso(t.arrival),'fare':t.fare}
@app.get('/trips')
def trips(db:DB,origin:str='',destination:str='',date:str=''):
    g=gate(); data=g.catalog()
    if data is None:
        data=[trip_json(t) for t in db.scalars(select(Trip).order_by(Trip.departure))]; g.cache_catalog(data)
    return [t for t in data if (not origin or origin.lower() in t['origin'].lower()) and (not destination or destination.lower() in t['destination'].lower()) and (not date or (datetime.fromisoformat(t['departure'].replace('Z',''))+timedelta(hours=5,minutes=30)).date().isoformat()==date)]
def get_trip(db,trip_id):
    t=db.get(Trip,trip_id)
    if not t: raise HTTPException(404,'Train not found')
    return t
def effective(s): return 'AVAILABLE' if s.state=='HELD' and s.expires and s.expires<=now() else s.state
@app.get('/trips/{trip_id}/seats')
def seats(trip_id:int,db:DB):
    get_trip(db,trip_id)
    return [{'id':s.id,'number':s.number,'status':effective(s)} for s in db.scalars(select(Seat).where(Seat.trip_id==trip_id).order_by(Seat.number))]
@app.post('/trips/{trip_id}/queue')
def join_queue(trip_id:int,db:DB,user:Auth):
    get_trip(db,trip_id); return gate().queue(trip_id,user,True)
@app.get('/trips/{trip_id}/queue')
def queue_status(trip_id:int,db:DB,user:Auth):
    get_trip(db,trip_id); return gate().queue(trip_id,user)
@app.post('/trips/{trip_id}/holds',status_code=201)
def reserve(trip_id:int,body:HoldRequest,db:DB,user:Auth):
    get_trip(db,trip_id); g=gate()
    if g.queue(trip_id,user)['status']!='ADMITTED': raise HTTPException(403,'Join the waiting room first')
    g.rate(user)
    s=db.scalar(select(Seat).where(Seat.id==body.seat_id,Seat.trip_id==trip_id).with_for_update())
    if not s: raise HTTPException(404,'Seat not found')
    if effective(s)!='AVAILABLE': raise HTTPException(409,'Seat no longer available')
    s.state='HELD'; s.hold_id=str(uuid.uuid4()); s.holder_id=user; s.expires=now()+timedelta(seconds=HOLD_SECONDS); db.commit()
    return {'hold_id':s.hold_id,'seat_id':s.id,'seat':s.number,'expires_at':iso(s.expires)}
def booking_json(b): return {'id':b.id,'hold_id':b.hold_id,'trip_id':b.trip_id,'seat_id':b.seat_id,'status':b.status,'fare':b.fare,'created_at':iso(b.created)}
@app.post('/holds/{hold_id}/confirm')
def confirm(hold_id:str,db:DB,user:Auth):
    s=db.scalar(select(Seat).where(Seat.hold_id==hold_id).with_for_update())
    existing=db.scalar(select(Booking).where(Booking.hold_id==hold_id))
    if existing:
        if existing.user_id!=user: raise HTTPException(404,'Hold not found')
        return booking_json(existing)
    if not s or s.holder_id!=user: raise HTTPException(404,'Hold not found')
    if s.state!='HELD' or effective(s)!='HELD': raise HTTPException(409,'Reservation expired')
    b=Booking(id=str(uuid.uuid4()),hold_id=hold_id,user_id=user,seat_id=s.id,trip_id=s.trip_id,status='CONFIRMED',fare=get_trip(db,s.trip_id).fare)
    s.state='BOOKED'; s.expires=None; db.add(b); db.commit(); return booking_json(b)
@app.get('/bookings')
def bookings(db:DB,user:Auth):
    return [booking_json(b)|{'seat':db.get(Seat,b.seat_id).number,'train':db.get(Trip,b.trip_id).name} for b in db.scalars(select(Booking).where(Booking.user_id==user).order_by(Booking.created.desc()))]
@app.post('/bookings/{booking_id}/cancel')
def cancel(booking_id:str,db:DB,user:Auth):
    # Read immutable seat id first, then lock seat and booking in the same order as confirm.
    b=db.scalar(select(Booking).where(Booking.id==booking_id,Booking.user_id==user))
    if not b: raise HTTPException(404,'Booking not found')
    s=db.scalar(select(Seat).where(Seat.id==b.seat_id).with_for_update())
    b=db.scalar(select(Booking).where(Booking.id==booking_id).with_for_update().execution_options(populate_existing=True))
    if b.status=='CANCELLED': return booking_json(b)
    if s.state!='BOOKED' or s.hold_id!=b.hold_id: raise HTTPException(409,'Seat state inconsistent')
    b.status='CANCELLED'; s.state='AVAILABLE'; s.hold_id=None; s.holder_id=None; s.expires=None; db.commit(); return booking_json(b)
