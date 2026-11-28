import json, math, datetime
from flask import jsonify, request, session


def install_shortlist_workspace(app, db):
    with db() as c:
        c.execute('CREATE TABLE IF NOT EXISTS model_shortlist (user_id INTEGER NOT NULL, property_id INTEGER NOT NULL, snapshot TEXT NOT NULL, PRIMARY KEY(user_id,property_id))')
        c.execute('CREATE TABLE IF NOT EXISTS shortlist_plans (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, property_id INTEGER NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL, visit_date TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)')
    def uid():
        return session.get('user_id') if session.get('user_logged_in') else None
    def err(message,status=400): return jsonify(error=message),status
    def recorded(c, pid):
        row=c.execute('SELECT p.*,d.name district,t.name taluk,v.name village FROM properties p LEFT JOIN districts d ON d.id=p.district_id LEFT JOIN taluks t ON t.id=p.taluk_id LEFT JOIN villages v ON v.id=p.village_id WHERE p.id=?',(pid,)).fetchone()
        if not row:return None
        p=dict(row)
        if p.get('source')=='Example inventory':p['owner_name']=p['owner_contact']=None
        return p
    def snapshot(p,pid):
        if not isinstance(p,dict) or p.get('source')!='Search scenario' or pid>=0:raise ValueError('Invalid modelled property')
        cat=p.get('property_type'); allowed=('Agricultural Land','Plot','House','Apartment','Villa','Commercial')
        if cat not in allowed:raise ValueError('Invalid category')
        price=float(p['price']);area=float(p['area_sqft'])
        if not all(math.isfinite(n) and 0<n<=1e13 for n in (price,area)):raise ValueError('Invalid area or price')
        out={k:str(p.get(k) or '')[:180] for k in ('title','district','taluk','village')}
        for k in ('district_id','taluk_id','village_id','bhk'):
            out[k]=int(p[k]) if p.get(k) not in (None,'') else None
        out.update(id=pid,property_type=cat,price=price,area_sqft=area,price_per_sqft=price/area,source='Search scenario',description='Saved modelled estimate, not a submitted listing.',owner_name=None,owner_contact=None)
        return out
    @app.route('/api/v2/shortlist-workspace',methods=['GET','POST'])
    def shortlist_workspace():
        u=uid()
        if not u:return err('Sign in as a customer first',401)
        if request.method=='GET':
            with db() as c:
                rows=[recorded(c,r[0]) for r in c.execute('SELECT property_id FROM saved WHERE user_id=?',(u,)).fetchall()]
                rows=[p for p in rows if p]
                rows.extend(json.loads(r[0]) for r in c.execute('SELECT snapshot FROM model_shortlist WHERE user_id=?',(u,)))
                plans=[dict(r) for r in c.execute('SELECT id,property_id,title,kind,message,visit_date,created_at FROM shortlist_plans WHERE user_id=? ORDER BY id DESC',(u,))]
            return jsonify(items=rows,plans=plans)
        d=request.get_json(silent=True) or {};action=d.get('action')
        try:
            with db() as c:
                if action=='remove_plan':
                    c.execute('DELETE FROM shortlist_plans WHERE id=? AND user_id=?',(int(d['plan_id']),u));return jsonify(ok=True)
                pid=int(d['id'])
                if action in ('save','remove'):
                    if pid<0:
                        if action=='save':
                            p=snapshot(d.get('property'),pid)
                            c.execute('INSERT OR REPLACE INTO model_shortlist VALUES(?,?,?)',(u,pid,json.dumps(p,allow_nan=False)))
                        else:c.execute('DELETE FROM model_shortlist WHERE user_id=? AND property_id=?',(u,pid))
                    elif action=='save':
                        if not recorded(c,pid):return err('Listing not found',404)
                        c.execute('INSERT OR IGNORE INTO saved(user_id,property_id) VALUES(?,?)',(u,pid))
                    else:c.execute('DELETE FROM saved WHERE user_id=? AND property_id=?',(u,pid))
                    return jsonify(saved=action=='save')
                if action in ('plan','send_estimate'):
                    if pid<0:
                        r=c.execute('SELECT snapshot FROM model_shortlist WHERE user_id=? AND property_id=?',(u,pid)).fetchone();p=json.loads(r[0]) if r else None
                    else:p=recorded(c,pid)
                    if not p or p.get('source') not in ('Search scenario','Example inventory'):return err('Select a saved estimate first')
                    kind=d.get('kind');msg=str(d.get('message') or '').strip();date=str(d.get('date') or '')
                    if kind not in ('Enquiry','Site visit') or not msg or len(msg)>1000:return err('Enter a request type and a message (1–1000 characters)')
                    if kind=='Site visit' and not date:return err('Choose a preferred date')
                    if date:
                        selected=datetime.date.fromisoformat(date)
                        today=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5,minutes=30))).date()
                        if selected<today:return err('Choose today or a future site-visit date (IST).')
                    if action=='send_estimate':
                        # A request for assistance, not a listing or a confirmed site visit.
                        # Use a separate snapshot: never publish a modelled property as inventory.
                        note=('Preferred date: '+selected.isoformat()+' · ' if date else '')+msg
                        if len(note)>1000:return err('Request message is too long')
                        price=float(p['price']);area=float(p['area_sqft'])
                        if not all(math.isfinite(n) and n>0 for n in (price,area)):return err('Invalid estimate')
                        locality=', '.join(str(p.get(k) or '') for k in ('village','taluk','district') if p.get(k))
                        eid=c.execute('INSERT INTO enquiries(user_id,property_id,kind,message) VALUES(?,0,?,?)',(u,kind,note)).lastrowid
                        c.execute('INSERT INTO request_estimates(enquiry_id,title,property_type,price,area_sqft,locality,source) VALUES(?,?,?,?,?,?,?)',(eid,str(p['title'])[:180],str(p['property_type'])[:80],price,area,locality[:600],p['source']))
                        return jsonify(ok=True,request_id=eid)
                    c.execute('INSERT INTO shortlist_plans(user_id,property_id,title,kind,message,visit_date) VALUES(?,?,?,?,?,?)',(u,pid,p['title'],kind,msg,date or None))
                    return jsonify(ok=True)
                return err('Unknown action')
        except (ValueError,TypeError,KeyError,OverflowError):return err('Check the property and request information')
