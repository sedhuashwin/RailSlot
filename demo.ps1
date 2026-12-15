$ErrorActionPreference='Stop'
$base='http://localhost:8003'
function Request($path,$method='GET',$headers=@{},$body=$null) {
  $params=@{Uri="$base$path";Method=$method;Headers=$headers}
  if ($null -ne $body) { $params.ContentType='application/json'; $params.Body=($body|ConvertTo-Json -Compress) }
  Invoke-RestMethod @params
}
$suffix=[guid]::NewGuid().ToString('N')
$a=Request '/auth/register' 'POST' @{} @{name='Arjun';email="arjun-$suffix@example.test";password='Demo-pass-123!'}
$b=Request '/auth/register' 'POST' @{} @{name='Vikram';email="vikram-$suffix@example.test";password='Demo-pass-123!'}
$ha=@{Authorization="Bearer $($a.token)"}; $hb=@{Authorization="Bearer $($b.token)"}
$t=(Request '/trips?origin=Chennai&destination=Bengaluru')[0]
$s=@((Request "/trips/$($t.id)/seats") | Where-Object status -eq 'AVAILABLE')[0]
if (!$s) { throw 'No available seats on demo train' }
$qa=Request "/trips/$($t.id)/queue" 'POST' $ha
$qb=Request "/trips/$($t.id)/queue" 'POST' $hb
if ($qa.status -ne 'ADMITTED' -or $qb.status -ne 'ADMITTED') { throw 'Waiting room busy; retry after active leases expire' }
$h=Request "/trips/$($t.id)/holds" 'POST' $ha @{seat_id=$s.id}
$rejected=$false
try { Request "/trips/$($t.id)/holds" 'POST' $hb @{seat_id=$s.id} | Out-Null } catch { if ([int]$_.Exception.Response.StatusCode -eq 409) {$rejected=$true} else {throw} }
if (!$rejected) {throw 'Expected competing hold to be rejected'}
$booking=Request "/holds/$($h.hold_id)/confirm" 'POST' $ha
$repeat=Request "/holds/$($h.hold_id)/confirm" 'POST' $ha
if ($booking.id -ne $repeat.id) {throw 'Duplicate confirmation detected'}
$cancel=Request "/bookings/$($booking.id)/cancel" 'POST' $ha
$after=@((Request "/trips/$($t.id)/seats") | Where-Object id -eq $s.id)[0]
[pscustomobject]@{Train=$t.name;Seat=$s.number;Arjun='Booking confirmed';Vikram='Competing hold rejected (409)';RepeatConfirmationSameID=($booking.id -eq $repeat.id);Cancellation=$cancel.status;FinalSeat=$after.status}|Format-List
