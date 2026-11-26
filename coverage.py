"""Deterministic synthetic search inventory; never written to the database.

300 scenarios at each exact geography level (50 per category). Prices are
arbitrary educational assumptions, NOT observed local prices or sale offers.
"""
from calculations import number
from city_price_model import model_rate
from inventory import LAND_TYPES

# category, starting BHK, starting area, area increment, starting unit rate
SCENARIOS=(('Agricultural Land',None,10890,5445,40),('Plot',None,600,60,900),('House',2,800,35,2200),('Apartment',1,550,25,3000),('Villa',3,1500,55,3800),('Commercial',None,300,45,3200))
PER_CATEGORY=50

# The most specific selected geography is the scenario scope. Do not imply
# a village is known when only a taluk or district was selected.
LEVELS={
 'district':('SELECT d.id district_id,NULL taluk_id,NULL village_id,d.name district,NULL taluk,NULL village,2000000000+d.id locid FROM districts d','d.id'),
 'taluk':('SELECT d.id district_id,t.id taluk_id,NULL village_id,d.name district,t.name taluk,NULL village,1000000000+t.id locid FROM taluks t JOIN districts d ON d.id=t.district_id','t.id'),
 'village':('SELECT d.id district_id,t.id taluk_id,v.id village_id,d.name district,t.name taluk,v.name village,v.id locid FROM villages v JOIN taluks t ON t.id=v.taluk_id JOIN districts d ON d.id=t.district_id','v.id')}


def search_coverage(c,args):
    c.create_function("model_rate",7,model_rate,deterministic=True)
    geo=[];params=[]
    level=next((k for k in ('village','taluk','district') if args.get(k)),'district')
    base,_=LEVELS[level]
    for key,col in [('district','d.id'),('taluk','t.id'),('village','v.id')]:
        if args.get(key):geo.append(col+'=?');params.append(int(args[key]))
    gwhere=' WHERE '+' AND '.join(geo) if geo else ''
    loc=base+gwhere
    keyword=str(args.get('q') or '').strip()[:120]
    # Keyword searches can also find named descendant taluks/villages when
    # the user has not selected them in the dropdowns. The parent constraints
    # still apply. Match names literally, not as SQL wildcard patterns.
    if keyword and level!='village':
        for child in (('taluk','village') if level=='district' else ('village',)):
            cb,_=LEVELS[child];col={'taluk':'t.name','village':'v.name'}[child]
            loc+=' UNION ALL '+cb+' WHERE '+ ' AND '.join(geo+['instr(lower('+col+'),lower(?))>0'])
            params+= [int(args[k]) for k in ('district','taluk','village') if args.get(k)]+[keyword]
    cat=str(args.get('category') or '').strip().lower()
    types= ('agricultural land','plot') if cat=='all land' else ('agricultural land',) if cat in LAND_TYPES else ('plot',) if cat in ('plot','site','land') else (cat,) if cat else tuple(x[0].lower() for x in SCENARIOS)
    templates=[(i,*row) for i,row in enumerate(SCENARIOS,1) if row[0].lower() in types]
    if not templates:return dict(items=[],total=0,page=1,pages=1)
    sql='''WITH RECURSIVE loc AS ('''+loc+'''), variants(n) AS (SELECT 0 UNION ALL SELECT n+1 FROM variants WHERE n<49),
        templates(k,property_type,base_bhk,base_area,area_step,base_rate) AS (VALUES '''+','.join('(?,?,?,?,?,?)' for _ in templates)+'''),
        raw AS (SELECT -(locid*1000+k*50+n) id,district_id,taluk_id,village_id,district,taluk,village,property_type,
            CASE WHEN base_bhk IS NULL THEN NULL ELSE base_bhk+(n%3) END bhk,
            base_area+area_step*n area_sqft,
            -- This deliberately arbitrary multiplier gives variety, not a regional estimate.
            model_rate(district,taluk,village,property_type,base_rate,locid,n) rate,
            property_type||' scenario '||printf('%02d',n+1)||' – '||coalesce(village,taluk,district) title
            FROM loc CROSS JOIN templates CROSS JOIN variants),
        amounts AS (SELECT *,CAST(round(area_sqft*rate/1000.0)*1000 AS INTEGER) price FROM raw),
        p AS (SELECT id,district_id,taluk_id,village_id,district,taluk,village,property_type,bhk,area_sqft,price,
            1.0*price/area_sqft price_per_sqft,title,'Search scenario' source,
            'Modelled property estimate. Selected city/category rates use indicative asking-price benchmarks; other rates remain planning assumptions. Not a verified property offer. No owner, availability or property documents are verified.' description,
            NULL owner_name,NULL owner_contact FROM amounts)'''
    params += [x for row in templates for x in row]
    filters=[];args2=[]
    if args.get('bhk'):filters.append('bhk=?');args2.append(int(args['bhk']))
    if keyword:filters.append("instr(lower(title||' '||coalesce(district,'')||' '||coalesce(taluk,'')||' '||coalesce(village,'')),lower(?))>0");args2.append(keyword)
    unit={'sqft':1,'acre':43560,'gunta':1089}.get(args.get('unit','sqft'))
    if unit is None:raise ValueError('Invalid unit')
    for key,col,op,mult in [('min','price','>=',1),('max','price','<=',1),('area','area_sqft','>=',unit),('maxarea','area_sqft','<=',unit)]:
        if args.get(key) not in ('',None):filters.append(col+op+'?');args2.append(number(args[key],0)*mult)
    for lo,hi in [('min','max'),('area','maxarea')]:
        if args.get(lo) not in ('',None) and args.get(hi) not in ('',None) and number(args[lo])>number(args[hi]):raise ValueError('Minimum exceeds maximum')
    where=' WHERE '+' AND '.join(filters) if filters else ''
    order={'price':'price ASC,id DESC','high':'price DESC,id DESC','area':'area_sqft DESC,id DESC'}.get(args.get('sort'),'id DESC')
    total=c.execute(sql+' SELECT count(*) FROM p'+where,params+args2).fetchone()[0];pages=max(1,(total+11)//12);page=min(pages,max(1,int(args.get('page',1))))
    items=[dict(r) for r in c.execute(sql+' SELECT * FROM p'+where+' ORDER BY '+order+' LIMIT 12 OFFSET ?',params+args2+[(page-1)*12])]
    return dict(items=items,total=total,page=page,pages=pages)
