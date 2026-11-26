"""Scenario analytics, never actual historical transactions or valuations."""
import datetime as dt
import math
from coverage import SCENARIOS, PER_CATEGORY, LEVELS
from calculations import describe, number
from city_price_model import model_rate

def scenario_market(c, args):
    category=args.get('category') or ''
    if category and category not in [r[0] for r in SCENARIOS]: raise ValueError('Invalid category')
    level=next((k for k in ('village','taluk','district') if args.get(k)),'district')
    filters=[];params=[]
    for k, col in [('district','d.id'),('taluk','t.id'),('village','v.id')]:
        if args.get(k):filters.append(col+'=?');params.append(int(args[k]))
    sql=LEVELS[level][0]+(' WHERE '+' AND '.join(filters) if filters else '')
    locs=[dict(r) for r in c.execute(sql,params)]
    def rows(locations):
        for l in locations:
            for cat,_,area,step,rate in SCENARIOS:
                if category and cat!=category:continue
                for n in range(PER_CATEGORY):
                    a=area+step*n; p=math.floor(a*model_rate(l['district'],l['taluk'],l['village'],cat,rate,l['locid'],n)/1000+0.5)*1000
                    yield (l,cat,p,a)
    selected=list(rows(locs));groups={};ds={}
    for l,cat,p,a in selected:
        groups.setdefault(cat,[]).append(p/a);ds.setdefault(l['district'],[]).append(p/a)
    stats=describe([p/a for l,cat,p,a in selected]);prices=describe([p for l,cat,p,a in selected])
    # Compare the selected level's child locations; village compares siblings.
    if args.get('village') and locs:
        comp_level='village'; comp_sql=LEVELS[comp_level][0]+' WHERE t.id=?'; comp_params=[locs[0]['taluk_id']]
    elif args.get('taluk') and locs:
        comp_level='village'; comp_sql=LEVELS[comp_level][0]+' WHERE t.id=?'; comp_params=[locs[0]['taluk_id']]
    elif args.get('district') and locs:
        comp_level='taluk'; comp_sql=LEVELS[comp_level][0]+' WHERE d.id=?'; comp_params=[locs[0]['district_id']]
    elif filters:comp_level=level;comp_sql=LEVELS[comp_level][0]+' WHERE 1=0';comp_params=[]
    else:comp_level='district';comp_sql=LEVELS[comp_level][0];comp_params=[]
    budget=number(args.get('budget') or 5000000,0);target=number(args.get('target_area') or 1200,1)
    comparisons=[]
    for l in c.execute(comp_sql,comp_params):
        l=dict(l); rr=list(rows([l])); s=describe([p/a for _,_,p,a in rr]);
        if s['count']:comparisons.append(dict(label=l[comp_level],id=l[comp_level+'_id'],count=s['count'],median=s['median'],estimated_cost=s['median']*target,within_budget=sum(p<=budget for _,_,p,a in rr),matching_area=sum(p<=budget and a>=target for _,_,p,a in rr)))
    comparisons.sort(key=lambda r:(r['median'],r['label']))
    today=dt.date.today(); ym=today.year*12+today.month-1
    start=dt.date.fromisoformat(args['start']) if args.get('start') else None;end=dt.date.fromisoformat(args['end']) if args.get('end') else today
    lo=start.year*12+start.month-1 if start else ym-11;hi=min(ym,end.year*12+end.month-1)
    if hi-lo>119:raise ValueError('Choose a date range of at most 120 months')
    growth=number(args.get('growth') or 6,-40,40);months=[]
    for m in range(lo,hi+1):
        if not selected:break
        factor=(1+growth/100)**((m-ym)/12)
        months.append({'label':f'{m//12:04d}-{m%12+1:02d}',**describe([p/a*factor for _,_,p,a in selected])})
    counts={t:c.execute('SELECT COUNT(*) FROM '+t).fetchone()[0] for t in ['districts','taluks','villages']};counts['listed']=c.execute("SELECT count(*) FROM properties WHERE source!='Example inventory'").fetchone()[0]
    return dict(stats=stats,price=prices,categories=[dict(label=k,**describe(v)) for k,v in sorted(groups.items())],districts=[dict(label=k,**describe(v)) for k,v in sorted(ds.items())],months=months,coverage=counts,mode='coverage',comparisons=comparisons,comparison_level=comp_level,budget=budget,target_area=target,within_budget=sum(p<=budget for _,_,p,a in selected),matching_area=sum(p<=budget and a>=target for _,_,p,a in selected),growth=growth)
