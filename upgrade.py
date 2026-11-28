import csv,io,sqlite3,datetime,base64,re
from flask import request,jsonify,session,Response
from calculations import number,describe,finance,decision

def install(app,db):
    with db() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS observations(id INTEGER PRIMARY KEY,district_id INTEGER NOT NULL,property_type TEXT NOT NULL,price REAL NOT NULL,area REAL NOT NULL,observed_on TEXT NOT NULL,source TEXT NOT NULL); CREATE TABLE IF NOT EXISTS saved(user_id INTEGER,property_id INTEGER,PRIMARY KEY(user_id,property_id)); CREATE TABLE IF NOT EXISTS enquiries(id INTEGER PRIMARY KEY,user_id INTEGER,property_id INTEGER,kind TEXT,message TEXT,status TEXT DEFAULT 'Pending',created_at TEXT DEFAULT CURRENT_TIMESTAMP); CREATE INDEX IF NOT EXISTS property_location ON properties(district_id,taluk_id,village_id);''')
        for col in ('taluk_id','village_id'):
            if col not in [r[1] for r in c.execute('PRAGMA table_info(observations)')]:c.execute('ALTER TABLE observations ADD COLUMN '+col+' INTEGER')
        c.execute('CREATE TABLE IF NOT EXISTS attachments(id INTEGER PRIMARY KEY,property_id INTEGER NOT NULL,name TEXT NOT NULL,mime TEXT NOT NULL,source TEXT NOT NULL,content BLOB NOT NULL)')
    def isadmin():return bool(session.get('admin_logged_in'))
    def uid():return session.get('user_id') if session.get('user_logged_in') else None
    def error(msg,status=400):return jsonify(error=msg),status
    from request_tracking import install_tracking
    install_tracking(app, db)
    @app.get('/api/v2/inventory')
    def inventory():
        from inventory import search_inventory
        try:
            with db() as c:return jsonify(search_inventory(c,request.args,bool(uid() or isadmin())))
        except (ValueError,TypeError):return error('Invalid filters. Check area, budget and page values.')
    @app.get('/api/v2/reference-cache')
    def reference_cache():
        from pathlib import Path
        from reference_media import cached
        return jsonify(cached(Path(__file__).resolve().parent))
    @app.get('/api/v2/reference-catalog')
    def reference_catalog():
        from pathlib import Path
        from reference_media import catalog
        return jsonify(catalog(Path(__file__).resolve().parent))
    @app.post('/api/v2/reference-import')
    def reference_import():
        if not isadmin():return error('Sign in as administrator first',403)
        from pathlib import Path
        from reference_media import import_photo
        try:return jsonify(import_photo(Path(__file__).resolve().parent,request.get_json(silent=True)))
        except (ValueError,TypeError,KeyError,OSError) as exc:return error('Photo import failed: '+str(exc))
    @app.post('/api/v2/risk')
    def risk():
        from risk_assessment import assess
        try:
            data=request.get_json(silent=True)
            if not isinstance(data,dict):raise ValueError('Provide property details')
            return jsonify(assess(data))
        except (ValueError,TypeError,KeyError) as exc:return error('Invalid risk assessment inputs: '+str(exc))
    @app.get('/api/v2/market')
    def market():
        mode=request.args.get('mode','verified');district=request.args.get('district');category=request.args.get('category');start=request.args.get('start');end=request.args.get('end');where=[];p=[]
        if mode not in ('coverage','example','verified'):return error('Invalid data mode')
        try:
            if start:datetime.date.fromisoformat(start)
            if end:datetime.date.fromisoformat(end)
            if start and end and start>end:return error('Start date must precede end date')
        except ValueError:return error('Invalid date')
        if mode=='coverage':
            from market_scenarios import scenario_market
            try:
                with db() as c:return jsonify(scenario_market(c,request.args))
            except (ValueError,TypeError):return error('Invalid scenario filters or date range (maximum 120 months)')
        if district:where.append('district_id=?');p.append(district)
        for k in ('taluk','village'):
            if request.args.get(k):where.append(k+'_id=?');p.append(request.args[k])
        if category:where.append('property_type=?');p.append(category)
        with db() as c:
            if mode=='example':
                where.append("source='Example inventory'");q='SELECT district_id,property_type,price,area_sqft area,NULL observed_on FROM properties WHERE '+' AND '.join(where)
            else:
                if start:where.append('observed_on>=?');p.append(start)
                if end:where.append('observed_on<=?');p.append(end)
                q='SELECT district_id,property_type,price,area,observed_on FROM observations'+(' WHERE '+' AND '.join(where) if where else '')
            rows=[dict(r) for r in c.execute(q,p)];names=dict(c.execute('SELECT id,name FROM districts').fetchall());counts={t:c.execute('SELECT COUNT(*) FROM '+t).fetchone()[0] for t in ['districts','taluks','villages']};counts['listed']=c.execute("SELECT count(*) FROM properties WHERE source!='Example inventory'").fetchone()[0]
        valid=[r for r in rows if r['area'] and r['area']>0 and r['price'] and r['price']>0];groups={};districts={};months={}
        for r in valid:
            rate=r['price']/r['area'];groups.setdefault(r['property_type'],[]).append(rate);districts.setdefault(names.get(r['district_id'],'Unknown'),[]).append(rate)
            if r['observed_on']:months.setdefault(r['observed_on'][:7],[]).append(rate)
        return jsonify(stats=describe([r['price']/r['area'] for r in valid]),price=describe([r['price'] for r in valid]),categories=[dict(label=k,**describe(v)) for k,v in sorted(groups.items())],districts=[dict(label=k,**describe(v)) for k,v in sorted(districts.items())],months=[dict(label=k,**describe(v)) for k,v in sorted(months.items())],coverage=counts,mode=mode)
    @app.post('/api/v2/observations')
    def observation():
        if not isadmin():return error('Admin only',403)
        d=request.get_json(silent=True) or {}
        try:
            date=datetime.date.fromisoformat(d['date']);price=number(d['price'],1);area=number(d['area'],1);source=str(d['source'] or '').strip();cat=str(d['category'] or '').strip();did=int(d['district']);assert source and cat in ('Agricultural Land','Plot','House','Apartment','Villa','Commercial') and date<=datetime.date.today()
            with db() as c:
                if not c.execute('SELECT 1 FROM districts WHERE id=?',(did,)).fetchone():return error('Invalid district')
                tid=int(d['taluk']) if d.get('taluk') else None;vid=int(d['village']) if d.get('village') else None
                if tid and not c.execute('SELECT 1 FROM taluks WHERE id=? AND district_id=?',(tid,did)).fetchone():return error('Invalid taluk')
                if vid and not c.execute('SELECT 1 FROM villages WHERE id=? AND taluk_id=?',(vid,tid)).fetchone():return error('Invalid village')
                c.execute('INSERT INTO observations(district_id,property_type,price,area,observed_on,source,taluk_id,village_id) VALUES(?,?,?,?,?,?,?,?)',(did,cat,price,area,str(date),source,tid,vid))
            return jsonify(ok=True)
        except (ValueError,TypeError,KeyError,AssertionError):return error('Complete valid observation and source')
    @app.post('/api/v2/finance')
    def financial():
        try:return jsonify(finance(request.get_json(silent=True) or {}))
        except (ValueError,TypeError,KeyError,OverflowError):return error('Check numerical inputs')
    @app.post('/api/v2/decision')
    def decide():
        try:return jsonify(decision(request.get_json(silent=True) or {}))
        except (ValueError,TypeError,KeyError):return error('Check numerical inputs')
    @app.post('/api/v2/saved/<int:pid>')
    def save(pid):
        if not uid():return error('Sign in as a customer first',401)
        with db() as c:
            if not c.execute('SELECT 1 FROM properties WHERE id=?',(pid,)).fetchone():return error('Property not found',404)
            if c.execute('DELETE FROM saved WHERE user_id=? AND property_id=?',(uid(),pid)).rowcount:return jsonify(saved=False)
            c.execute('INSERT INTO saved VALUES(?,?)',(uid(),pid));return jsonify(saved=True)
    @app.get('/api/v2/saved')
    def saved():
        if not uid():return error('Sign in as a customer first',401)
        with db() as c:return jsonify([dict(r) for r in c.execute('SELECT p.id,p.title,p.price,p.area_sqft,p.source FROM properties p JOIN saved s ON p.id=s.property_id WHERE s.user_id=?',(uid(),))])
    @app.route('/api/v2/enquiries',methods=['GET','POST'])
    def enquiries():
        if request.method=='GET':
            if not (uid() or isadmin()):return error('Sign in first',401)
            with db() as c:return jsonify([dict(r) for r in c.execute(('SELECT e.*,p.title,u.name AS customer_name,u.email AS customer_email FROM enquiries e JOIN properties p ON p.id=e.property_id LEFT JOIN users u ON u.id=e.user_id' if isadmin() else 'SELECT e.*,p.title FROM enquiries e JOIN properties p ON p.id=e.property_id WHERE e.user_id=?')+' ORDER BY e.id DESC',[] if isadmin() else [uid()])])
        if not uid():return error('Sign in as a customer first',401)
        d=request.get_json(silent=True) or {};message=str(d.get('message','')).strip();kind=d.get('kind')
        if not message or len(message)>1000 or kind not in ['Enquiry','Site visit']:return error('Invalid request')
        if kind=='Site visit':
            # Accept the structured date and the previous client's date-prefixed message.
            prefix=re.match(r'^Preferred date: (\d{4}-\d{2}-\d{2}) · ',message)
            raw=d.get('visit_date') or (prefix.group(1) if prefix else '')
            try:
                if not isinstance(raw,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',raw):raise ValueError()
                visit=datetime.date.fromisoformat(raw)
                today=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5,minutes=30))).date()
                if visit<today:return error('Choose today or a future site-visit date (IST).')
            except ValueError:return error('Choose a valid preferred site-visit date.')
            if prefix:message=message[prefix.end():].strip()
            if not message:return error('Enter a request message.')
            message='Preferred date: '+visit.isoformat()+' · '+message
            if len(message)>1000:return error('Request message is too long.')
        with db() as c:
            if not c.execute("SELECT 1 FROM properties WHERE id=? AND source!='Example inventory'",(d.get('id'),)).fetchone():return error('Requests require a real submitted listing')
            cur=c.execute('INSERT INTO enquiries(user_id,property_id,kind,message) VALUES(?,?,?,?)',(uid(),d['id'],kind,message))
            eid=cur.lastrowid
        return jsonify(ok=True,request_id=eid)
    @app.patch('/api/v2/enquiries/<int:eid>')
    def status(eid):
        from request_tracking import update_request
        return update_request(db,eid)
    @app.delete('/api/v2/properties/<int:pid>')
    def remove(pid):
        if not isadmin():return error('Admin only',403)
        with db() as c:
            if not c.execute('SELECT 1 FROM properties WHERE id=?',(pid,)).fetchone():return error('Property not found',404)
            if c.execute('SELECT 1 FROM enquiries WHERE property_id=? LIMIT 1',(pid,)).fetchone():return error('Cannot delete a property with request history.',409)
            c.execute('DELETE FROM attachments WHERE property_id=?',(pid,));c.execute('DELETE FROM saved WHERE property_id=?',(pid,));c.execute('DELETE FROM properties WHERE id=?',(pid,))
        return jsonify(ok=True)
    @app.get('/api/v2/export')
    def export():
        if not isadmin():return error('Admin only',403)
        with db() as c:rows=c.execute('SELECT id,title,property_type,price,area_sqft,source FROM properties').fetchall()
        f=io.StringIO();w=csv.writer(f);w.writerow(['id','title','type','price','area','source'])
        for row in rows:w.writerow(["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v for v in row])
        return Response(f.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=inventory.csv'})

    @app.route('/api/v2/media/<int:pid>',methods=['GET','POST'])
    def media(pid):
        with db() as c:
            prop=c.execute('SELECT source FROM properties WHERE id=?',(pid,)).fetchone()
            if not prop:return error('Property not found',404)
            if request.method=='GET':
                rows=c.execute('SELECT id,name,mime,source FROM attachments WHERE property_id=? ORDER BY id',(pid,)).fetchall()
                permitted=can_read_document(c,pid)
                return jsonify([dict(r) for r in rows if r['mime']!='application/pdf' or permitted])
            if not isadmin():return error('Admin only',403)
            if prop['source']=='Example inventory':return error('Only authorized listings accept media')
            d=request.get_json(silent=True) or {}
            try:
                name=re.sub(r'[^a-zA-Z0-9._-]','_',str(d['name']))[:100] or 'attachment';source=str(d['source']).strip();mime=d['mime'];content=base64.b64decode(d['content'],validate=True)
                if d.get('authorized') is not True or not source or not 0<len(content)<=5*1024*1024:return error('Authorization, source and file size up to 5 MB required')
                if not ((mime=='image/jpeg' and content.startswith(b'\xff\xd8\xff')) or (mime=='image/png' and content.startswith(b'\x89PNG\r\n\x1a\n')) or (mime=='application/pdf' and content.startswith(b'%PDF-'))):return error('Only JPEG, PNG and PDF supported')
                if c.execute('SELECT COUNT(*) FROM attachments WHERE property_id=?',(pid,)).fetchone()[0]>=10:return error('Maximum ten attachments per listing')
                c.execute('INSERT INTO attachments(property_id,name,mime,source,content) VALUES(?,?,?,?,?)',(pid,name,mime,source,content));return jsonify(ok=True)
            except (KeyError,TypeError,ValueError):return error('Invalid attachment')
    def can_read_document(c,pid):
        return isadmin() or bool(uid() and c.execute("SELECT 1 FROM enquiries WHERE property_id=? AND user_id=? AND status IN ('Accepted','Scheduled','Rescheduled','Completed') LIMIT 1",(pid,uid())).fetchone())
    @app.get('/api/v2/attachment/<int:aid>')
    def attachment(aid):
        with db() as c:r=c.execute('SELECT a.* FROM attachments a JOIN properties p ON p.id=a.property_id WHERE a.id=?',(aid,)).fetchone()
        if not r:return error('Attachment not found',404)
        if r['mime']=='application/pdf':
            with db() as c:
                if not can_read_document(c,r['property_id']):return error('Document requires an accepted request or admin access',403 if uid() else 401)
        return Response(r['content'],mimetype=r['mime'],headers={'Content-Disposition':('attachment' if r['mime']=='application/pdf' else 'inline')+'; filename="'+r['name']+'"','X-Content-Type-Options':'nosniff','Cache-Control':'no-store'})
    @app.delete('/api/v2/attachment/<int:aid>')
    def delete_attachment(aid):
        if not isadmin():return error('Admin only',403)
        with db() as c:
            if not c.execute('DELETE FROM attachments WHERE id=?',(aid,)).rowcount:return error('Attachment not found',404)
        return jsonify(ok=True)
    @app.patch('/api/v2/properties/<int:pid>')
    def edit_property(pid):
        if not isadmin():return error('Admin only',403)
        d=request.get_json(silent=True) or {}
        try:
            price=number(d['price'],1);area=number(d['area'],1);title=str(d['title']).strip();description=str(d.get('description','')).strip()[:2000]
            if not title or len(title)>120:return error('Enter a valid title')
            with db() as c:
                if not c.execute('UPDATE properties SET title=?,price=?,area_sqft=?,price_per_sqft=?,description=? WHERE id=?',(title,price,area,price/area,description,pid)).rowcount:return error('Not found',404)
            return jsonify(ok=True)
        except (KeyError,TypeError,ValueError):return error('Invalid price or area')

# final-security-v1
