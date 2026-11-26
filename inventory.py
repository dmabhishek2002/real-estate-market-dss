"""Parameterized search shared by Flask and offline integration tests."""
from calculations import number

LAND_TYPES=('agricultural land','agriculture land','agricultural','agriculture','farm land','farmland','farm')

def _search_inventory_single(connection,args,authorized=False):
    if args.get("mode")=="coverage":
        from coverage import search_coverage
        return search_coverage(connection,args)
    clauses=[];params=[]
    for key,col in [('district','district_id'),('taluk','taluk_id'),('village','village_id'),('bhk','bhk')]:
        if args.get(key):clauses.append('p.'+col+'=?');params.append(args[key])
    category=str(args.get('category') or '').strip().lower()
    if category:
        if category in LAND_TYPES or category=='all land':
            types=LAND_TYPES+ (('plot','site','land') if category=='all land' else ())
        elif category in ('plot','site','land'):types=('plot','site','land')
        else:types=(category,)
        clauses.append('lower(trim(p.property_type)) IN ('+','.join('?' for _ in types)+')');params.extend(types)
    mode=args.get('mode','verified')
    clauses.append("p.source='Example inventory'" if mode=='example' else "p.source IS NOT NULL AND p.source!='Example inventory'")
    keyword=str(args.get('q') or '').strip()[:120]
    if keyword:
        clauses.append("instr(lower(coalesce(p.title,'')||' '||coalesce(p.property_type,'')||' '||coalesce(d.name,'')||' '||coalesce(t.name,'')||' '||coalesce(v.name,'')),lower(?))>0");params.append(keyword)
    unit=args.get('unit','sqft');factor={'sqft':1,'acre':43560,'gunta':1089}.get(unit)
    if factor is None:raise ValueError('Invalid area unit')
    for key,col,op,mult in [('min','price','>=',1),('max','price','<=',1),('area','area_sqft','>=',factor),('maxarea','area_sqft','<=',factor)]:
        if args.get(key) not in ('',None):clauses.append('p.'+col+op+'?');params.append(number(args[key],0)*mult)
    for lo,hi in [('min','max'),('area','maxarea')]:
        if args.get(lo) not in ('',None) and args.get(hi) not in ('',None) and number(args[lo])>number(args[hi]):raise ValueError('Minimum cannot exceed maximum')
    order={'price':'p.price ASC,p.id','high':'p.price DESC,p.id','area':'p.area_sqft DESC,p.id','latest':'p.id DESC'}.get(args.get('sort'),'p.id DESC')
    page=max(1,int(args.get('page',1)));where=' WHERE '+' AND '.join(clauses)
    base=' FROM properties p LEFT JOIN districts d ON d.id=p.district_id LEFT JOIN taluks t ON t.id=p.taluk_id LEFT JOIN villages v ON v.id=p.village_id'
    total=connection.execute('SELECT COUNT(*)'+base+where,params).fetchone()[0];pages=max(1,(total+11)//12);page=min(page,pages)
    rows=[dict(r) for r in connection.execute('SELECT p.*,d.name district,t.name taluk,v.name village'+base+where+' ORDER BY '+order+' LIMIT 12 OFFSET ?',params+[(page-1)*12])]
    for r in rows:
        if not authorized or r['source']=='Example inventory':r['owner_contact']=None;r['owner_name']=None
    return dict(items=rows,total=total,page=page,pages=pages)

# combined-search-v1: submitted records first, then modelled estimates.
# Existing source-specific search and all its inclusive filters remain intact.
def search_inventory(connection,args,authorized=False):
    if args.get('mode') != 'combined':
        return _search_inventory_single(connection,args,authorized)
    filters=dict(args)
    def fetch(mode,page):
        return _search_inventory_single(connection,dict(filters,mode=mode,page=page),authorized)
    first=fetch('verified',1); estimates=fetch('coverage',1)
    submitted_total=first['total']; estimate_total=estimates['total']
    total=submitted_total+estimate_total; pages=max(1,(total+11)//12)
    page=min(pages,max(1,int(args.get('page',1))))
    offset=(page-1)*12
    def take(mode,start,count,initial):
        if count<=0:return []
        p=start//12+1; skip=start%12
        data=initial if p==1 else fetch(mode,p)
        rows=data['items'][skip:skip+count]
        if len(rows)<count and p<data['pages']:
            rows+=fetch(mode,p+1)['items'][:count-len(rows)]
        return rows
    count=min(12,max(0,submitted_total-offset))
    items=take('verified',offset,count,first)
    est_start=max(0,offset-submitted_total)
    remaining=min(12-len(items),max(0,estimate_total-est_start))
    items+=take('coverage',est_start,remaining,estimates)
    return dict(items=items,total=total,page=page,pages=pages,submitted_total=submitted_total,estimate_total=estimate_total)
