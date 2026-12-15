import os, sys, uuid, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, func
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app as m

class FakeGate:
    """Local smoke tests only. Redis scripts are tested separately with real Redis."""
    def __init__(self): self.admitted=set()
    def ping(self): return True
    def catalog(self): return None
    def cache_catalog(self,data): pass
    def queue(self,trip,user,join=False):
        if join: self.admitted.add((trip,user))
        return {'status':'ADMITTED' if (trip,user) in self.admitted else 'NOT_JOINED','position':0,'seconds_left':90}
    def rate(self,user): pass

@pytest.fixture(scope='module')
def env(tmp_path_factory):
    url=os.getenv('TEST_DATABASE_URL')
    if url and not url.split('?')[0].endswith('/railslot_test'): raise RuntimeError('Refusing to use a non-test database')
    engine=m.make_engine(url or 'sqlite:///'+str(tmp_path_factory.mktemp('db')/'test.db'))
    previous=(m.engine,m.SessionLocal,m._gate)
    m.engine=engine; m.SessionLocal=m.sessionmaker(engine,expire_on_commit=False)
    m.Base.metadata.drop_all(engine)
    if url:
        os.environ['REDIS_PREFIX']='railslot-test-'+uuid.uuid4().hex
        m._gate=m.RedisGate()
    else: m._gate=FakeGate()
    with TestClient(m.app) as c: yield c, bool(url)
    if url:
        g=m._gate
        for k in g.r.scan_iter(match=g.prefix+':*'): g.r.delete(k)
    m.Base.metadata.drop_all(engine); engine.dispose()
    m.engine,m.SessionLocal,m._gate=previous

def user(c,name='Arjun'):
    r=c.post('/auth/register',json={'name':name,'email':uuid.uuid4().hex+'@example.test','password':'demo-pass-123'})
    assert r.status_code==201,r.text
    return {'Authorization':'Bearer '+r.json()['token']}
def trip(c,n=0): return c.get('/trips').json()[n]['id']
def seat(c,t,n=0): return c.get(f'/trips/{t}/seats').json()[n]['id']
def join(c,t,h): return c.post(f'/trips/{t}/queue',headers=h)
def hold(c,t,s,h): return c.post(f'/trips/{t}/holds',headers=h,json={'seat_id':s})
def confirm(c,h,hid): return c.post(f'/holds/{hid}/confirm',headers=h)
def cancel(c,h,b): return c.post(f'/bookings/{b}/cancel',headers=h)
def status(c,t,s): return next(x['status'] for x in c.get(f'/trips/{t}/seats').json() if x['id']==s)

def test_health_and_catalog(env):
    c,_=env; assert c.get('/health').json()['status']=='healthy'; r=c.get('/trips?origin=Chennai&destination=Bengaluru'); assert len(r.json())==6; assert len(c.get(f'/trips/{r.json()[0]["id"]}/seats').json())==24

def test_authentication(env):
    c,_=env; email=uuid.uuid4().hex+'@example.test'; body={'name':'Vikram','email':email,'password':'demo-pass-123'}
    assert c.post('/auth/register',json=body).status_code==201; assert c.post('/auth/register',json=body).status_code==409
    assert c.post('/auth/login',json={'email':email,'password':'wrong'}).status_code==401
    assert c.post('/auth/login',json={'email':email,'password':body['password']}).status_code==200
    assert c.get('/bookings').status_code==401

def test_queue_required(env):
    c,_=env;t=trip(c,0);h=user(c);assert hold(c,t,seat(c,t),h).status_code==403

def test_booking_and_replay(env):
    c,_=env;t=trip(c,1);s=seat(c,t);h=user(c); assert join(c,t,h).json()['status']=='ADMITTED'
    r=hold(c,t,s,h); assert r.status_code==201,r.text; hid=r.json()['hold_id']; assert status(c,t,s)=='HELD'
    a=confirm(c,h,hid); b=confirm(c,h,hid); assert a.status_code==200 and a.json()['id']==b.json()['id']; assert status(c,t,s)=='BOOKED'; assert len(c.get('/bookings',headers=h).json())==1

def test_ownership_and_cancellation(env):
    c,_=env;t=trip(c,2);s=seat(c,t);a=user(c);b=user(c);join(c,t,a)
    hid=hold(c,t,s,a).json()['hold_id'];assert confirm(c,b,hid).status_code==404
    bid=confirm(c,a,hid).json()['id'];assert cancel(c,b,bid).status_code==404;assert cancel(c,a,bid).json()['status']=='CANCELLED';assert cancel(c,a,bid).json()['status']=='CANCELLED';assert status(c,t,s)=='AVAILABLE'

def test_expired_hold_reclaim(env):
    c,_=env;t=trip(c,3);s=seat(c,t);a=user(c);b=user(c);join(c,t,a);join(c,t,b)
    hid=hold(c,t,s,a).json()['hold_id']
    with m.SessionLocal() as db:
        x=db.get(m.Seat,s);x.expires=m.now()-timedelta(seconds=1);db.commit()
    assert status(c,t,s)=='AVAILABLE';assert confirm(c,a,hid).status_code==409
    new=hold(c,t,s,b);assert new.status_code==201;assert new.json()['hold_id']!=hid
    assert confirm(c,a,hid).status_code==404;assert confirm(c,b,new.json()['hold_id']).status_code==200

def test_second_sequential_hold_rejected(env):
    c,_=env;t=trip(c,4);s=seat(c,t);a=user(c);b=user(c);join(c,t,a);join(c,t,b)
    assert hold(c,t,s,a).status_code==201;assert hold(c,t,s,b).status_code==409

def race(fn,items):
    barrier=threading.Barrier(len(items))
    def work(x): barrier.wait(timeout=10); return fn(x)
    with ThreadPoolExecutor(max_workers=len(items)) as pool:return list(pool.map(work,items))

def test_mysql_concurrent_seat_hold(env):
    c,live=env
    if not live: pytest.skip('Requires live MySQL and Redis')
    t=trip(c,5);s=seat(c,t);hs=[user(c) for _ in range(5)]
    for h in hs: assert join(c,t,h).json()['status']=='ADMITTED'
    results=race(lambda h:hold(c,t,s,h),hs);codes=[r.status_code for r in results];print('Concurrent hold HTTP statuses:',codes)
    assert sorted(codes)==[201,409,409,409,409]

def test_mysql_concurrent_confirm(env):
    c,live=env
    if not live: pytest.skip('Requires live MySQL and Redis')
    t=trip(c,6);s=seat(c,t);h=user(c);join(c,t,h);hid=hold(c,t,s,h).json()['hold_id']
    rs=race(lambda _:confirm(c,h,hid),range(4));assert all(r.status_code==200 for r in rs);assert len({r.json()['id'] for r in rs})==1
    with m.SessionLocal() as db: assert db.scalar(select(func.count()).select_from(m.Booking).where(m.Booking.hold_id==hid))==1
    print('Concurrent confirmation: 4 responses, one booking record')

def test_redis_fifo_and_rate(env):
    c,live=env
    if not live: pytest.skip('Requires live Redis')
    t=trip(c,7);hs=[user(c) for _ in range(7)];qs=[join(c,t,h).json() for h in hs]
    assert [q['status'] for q in qs]==['ADMITTED']*5+['WAITING']*2;assert [q['position'] for q in qs[-2:]]==[1,2]
    import jwt
    uid=jwt.decode(hs[0]['Authorization'][7:],m.SECRET,algorithms=['HS256'])['sub']
    g=m.gate();g.r.zadd(f'{g.prefix}:trip:{t}:active',{uid:time.time()-1})
    assert c.get(f'/trips/{t}/queue',headers=hs[5]).json()['status']=='ADMITTED';assert c.get(f'/trips/{t}/queue',headers=hs[6]).json()['position']==1
    uid=int(uid)
    for _ in range(12):g.rate(uid)
    with pytest.raises(m.HTTPException) as e:g.rate(uid)
    assert e.value.status_code==429
    print('Redis FIFO: first five admitted; sixth before seventh; rate limit enforced')
