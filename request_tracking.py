"""Persistent, account-scoped request workflow for the existing Flask application."""
import datetime as dt
import re
from contextlib import closing

IST=dt.timezone(dt.timedelta(hours=5,minutes=30))
TERMINAL={'Completed','Rejected','Closed'}

def migrate(c):
    c.executescript('''
    CREATE TABLE IF NOT EXISTS request_estimates (
        enquiry_id INTEGER PRIMARY KEY, title TEXT NOT NULL, property_type TEXT NOT NULL,
        price REAL NOT NULL, area_sqft REAL NOT NULL, locality TEXT NOT NULL,
        source TEXT NOT NULL);
    CREATE TRIGGER IF NOT EXISTS tracking_estimate_delete AFTER DELETE ON enquiries BEGIN
        DELETE FROM request_estimates WHERE enquiry_id=OLD.id;
    END;
    CREATE TABLE IF NOT EXISTS request_appointments (
        enquiry_id INTEGER PRIMARY KEY, visit_date TEXT, visit_time TEXT, meeting TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS request_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, enquiry_id INTEGER NOT NULL,
        action TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
        visit_date TEXT, visit_time TEXT, meeting TEXT, happened_at TEXT);
    CREATE INDEX IF NOT EXISTS request_events_enquiry ON request_events(enquiry_id,id);
    CREATE TRIGGER IF NOT EXISTS tracking_request_insert AFTER INSERT ON enquiries BEGIN
        INSERT INTO request_events(enquiry_id,action,status,happened_at)
        VALUES(NEW.id,'Submitted','Pending',NEW.created_at);
    END;
    CREATE TRIGGER IF NOT EXISTS tracking_request_delete AFTER DELETE ON enquiries BEGIN
        DELETE FROM request_events WHERE enquiry_id=OLD.id;
        DELETE FROM request_appointments WHERE enquiry_id=OLD.id;
    END;
    INSERT INTO request_events(enquiry_id,action,status,happened_at)
      SELECT e.id,'Submitted','Pending',e.created_at FROM enquiries e
      WHERE NOT EXISTS(SELECT 1 FROM request_events h WHERE h.enquiry_id=e.id);
    INSERT INTO request_events(enquiry_id,action,status,happened_at)
      SELECT e.id,'Previous status',e.status,NULL FROM enquiries e
      WHERE e.status!='Pending' AND NOT EXISTS(SELECT 1 FROM request_events h WHERE h.enquiry_id=e.id AND h.status=e.status);
    ''')

def options(status,kind):
    if status in TERMINAL:return []
    if status=='Pending':return ['Accepted','Rejected','Closed','Note']
    if status=='Accepted':return (['Scheduled','Completed'] if kind=='Site visit' else ['Completed'])+['Rejected','Closed','Note']
    if status in ('Scheduled','Rescheduled'):return ['Rescheduled','Completed','Closed','Note']
    return []

def clean(value,limit,name):
    if value is None:return ''
    if not isinstance(value,str):raise ValueError(name+' must be text.')
    value=value.strip()
    if len(value)>limit:raise ValueError(name+' is too long.')
    return value

def change(c,eid,payload,now=None):
    """Run inside a write transaction. Only the authenticated admin route calls this."""
    r=c.execute('SELECT * FROM enquiries WHERE id=?',(eid,)).fetchone()
    if not r:raise LookupError('Request not found')
    action=payload.get('status'); old=r['status']; kind=r['kind']
    if not isinstance(action,str):raise ValueError('Select a request action.')
    expected=payload.get('expected_status')
    if expected is not None and expected!=old:raise RuntimeError('Request changed. Refresh before trying again.')
    if action==old and action!='Rescheduled':return old # safe repeat of an existing transition
    if action not in options(old,kind):raise ValueError('This action is not available for the current request status.')
    note=clean(payload.get('note'),1000,'Remarks')
    if action in ('Rejected','Closed','Note') and not note:
        # Preserve compatibility with legacy Close calls; new UI always requests a reason.
        if action!='Closed' or 'note' in payload:raise ValueError('Enter a reason or message.')
    if action=='Completed' and not note:
        raise ValueError('Enter completion remarks for the customer.')
    date=time=meeting=None
    now=now or dt.datetime.now(IST)
    if action in ('Scheduled','Rescheduled'):
        date=clean(payload.get('visit_date'),10,'Visit date');time=clean(payload.get('visit_time'),5,'Visit time');meeting=clean(payload.get('meeting'),300,'Meeting location')
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date) or not re.fullmatch(r'\d{2}:\d{2}',time) or not meeting:raise ValueError('Enter appointment date, time and meeting location.')
        try:when=dt.datetime.combine(dt.date.fromisoformat(date),dt.time.fromisoformat(time),IST)
        except ValueError:raise ValueError('Invalid appointment date or time.')
        if when<=now:raise ValueError('Choose a future appointment time (IST).')
        c.execute('INSERT INTO request_appointments(enquiry_id,visit_date,visit_time,meeting,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(enquiry_id) DO UPDATE SET visit_date=excluded.visit_date,visit_time=excluded.visit_time,meeting=excluded.meeting,updated_at=excluded.updated_at',(eid,date,time,meeting,now.isoformat(timespec='seconds')))
    if action!='Note':
        if c.execute('UPDATE enquiries SET status=? WHERE id=? AND status=?',(action,eid,old)).rowcount!=1:raise RuntimeError('Request changed. Refresh before trying again.')
    new=old if action=='Note' else action
    c.execute('INSERT INTO request_events(enquiry_id,action,status,note,visit_date,visit_time,meeting,happened_at) VALUES(?,?,?,?,?,?,?,?)',(eid,action,new,note,date,time,meeting,now.isoformat(timespec='seconds')))
    return new

def read_requests(c,admin=False,uid=None):
    if not admin and uid is None:raise PermissionError('Sign in first')
    cols=',u.name customer_name,u.email customer_email,u.phone customer_phone' if admin else ''
    join=' LEFT JOIN users u ON u.id=e.user_id' if admin else ''
    q='SELECT e.*,COALESCE(x.title,p.title) title,COALESCE(x.property_type,p.property_type) property_type,COALESCE(x.price,p.price) price,COALESCE(x.area_sqft,p.area_sqft) area_sqft,x.locality estimate_locality,x.source estimate_source,(SELECT MIN(m.id) FROM attachments m WHERE m.property_id=e.property_id AND m.mime IN (\'image/jpeg\',\'image/png\')) photo_id,a.visit_date,a.visit_time,a.meeting'+cols+' FROM enquiries e LEFT JOIN properties p ON p.id=e.property_id LEFT JOIN request_estimates x ON x.enquiry_id=e.id LEFT JOIN request_appointments a ON a.enquiry_id=e.id'+join
    rows=[dict(r) for r in c.execute(q+('' if admin else ' WHERE e.user_id=?')+' ORDER BY e.id DESC',() if admin else (uid,))]
    for r in rows:
        r['events']=[dict(e) for e in c.execute('SELECT action,status,note,visit_date,visit_time,meeting,happened_at FROM request_events WHERE enquiry_id=? ORDER BY id',(r['id'],))]
        if admin:r['actions']=options(r['status'],r['kind'])
    return rows

def install_tracking(app,db):
    from flask import session,jsonify
    with closing(db()) as c:
        with c:migrate(c)
    @app.get('/api/v2/request-tracking')
    def tracked_requests():
        admin=bool(session.get('admin_logged_in'));uid=session.get('user_id') if session.get('user_logged_in') else None
        if not admin and not uid:return jsonify(error='Sign in first'),401
        with closing(db()) as c:
            return jsonify(read_requests(c,admin,uid))

def update_request(db,eid):
    from flask import session,jsonify,request
    if not session.get('admin_logged_in'):return jsonify(error='Admin only'),403
    payload=request.get_json(silent=True)
    if not isinstance(payload,dict):return jsonify(error='Invalid request'),400
    try:
        with closing(db()) as c:
            with c:
                c.execute('BEGIN IMMEDIATE')
                status=change(c,eid,payload)
        return jsonify(ok=True,status=status)
    except LookupError as e:return jsonify(error=str(e)),404
    except ValueError as e:return jsonify(error=str(e)),400
    except RuntimeError as e:return jsonify(error=str(e)),409

# request-tracking-v3


# automatic-map-sharing-v1
from urllib.parse import urlencode

def tracking_map_location(c, property_id):
    row=c.execute("SELECT d.name AS district,t.name AS taluk,v.name AS village FROM properties p LEFT JOIN districts d ON d.id=p.district_id LEFT JOIN taluks t ON t.id=p.taluk_id LEFT JOIN villages v ON v.id=p.village_id WHERE p.id=?",(property_id,)).fetchone()
    if not row or not any(row):return None
    parts=list(dict.fromkeys(str(x).strip() for x in (row['village'],row['taluk'],row['district'],'Karnataka','India') if x and str(x).strip()))
    label=', '.join(parts)
    return dict(label=label,url='https://www.google.com/maps/search/?'+urlencode({'api':1,'query':label}),embed='https://maps.google.com/maps?'+urlencode({'q':label,'output':'embed'}),precision='Registered locality — exact property pin not verified')

_tracking_map_read_original=read_requests
def read_requests(c,admin=False,uid=None):
    rows=_tracking_map_read_original(c,admin,uid)
    for r in rows:
        event=c.execute("SELECT note,happened_at FROM request_events WHERE enquiry_id=? AND action='Map shared' ORDER BY id DESC LIMIT 1",(r['id'],)).fetchone()
        if event:
            label=event['note']
            r['shared_map']=dict(label=label,url='https://www.google.com/maps/search/?'+urlencode({'api':1,'query':label}),embed='https://maps.google.com/maps?'+urlencode({'q':label,'output':'embed'}),precision='Registered locality — exact property pin not verified',shared_at=event['happened_at'])
        if admin and not r.get('estimate_source') and r['status'] in ('Accepted','Scheduled','Rescheduled'):
            r['available_map']=tracking_map_location(c,r['property_id'])
    return rows

_tracking_map_install_original=install_tracking
def install_tracking(app,db):
    _tracking_map_install_original(app,db)
    from flask import session,jsonify
    @app.post('/api/v2/request-tracking/<int:eid>/share-map')
    def share_request_map(eid):
        if not session.get('admin_logged_in'):return jsonify(error='Admin only'),403
        with closing(db()) as c:
            with c:
                c.execute('BEGIN IMMEDIATE')
                r=c.execute('SELECT property_id,status FROM enquiries WHERE id=?',(eid,)).fetchone()
                if not r:return jsonify(error='Request not found'),404
                if r['status'] not in ('Accepted','Scheduled','Rescheduled'):return jsonify(error='Accept the request before sharing its map.'),409
                if c.execute('SELECT 1 FROM request_estimates WHERE enquiry_id=?',(eid,)).fetchone():return jsonify(error='Estimated property has no verified property map.'),409
                loc=tracking_map_location(c,r['property_id'])
                if not loc:return jsonify(error='No registered locality for this property.'),400
                previous=c.execute("SELECT note FROM request_events WHERE enquiry_id=? AND action='Map shared' ORDER BY id DESC LIMIT 1",(eid,)).fetchone()
                if previous and previous['note']==loc['label']:return jsonify(ok=True,already_shared=True)
                c.execute('INSERT INTO request_events(enquiry_id,action,status,note,happened_at) VALUES(?,?,?,?,?)',(eid,'Map shared',r['status'],loc['label'],dt.datetime.now(IST).isoformat(timespec='seconds')))
        return jsonify(ok=True)
