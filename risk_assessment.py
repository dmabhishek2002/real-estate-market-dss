"""Self-reported due diligence screening; no verified legal or market conclusion."""
from calculations import number
COMMON=(('title','Title and encumbrance',25),('approvals','Applicable permissions / approvals',20),('access','Legal access and connectivity',10),('hazards','Flood / physical hazards reviewed',10),('market','Independent price evidence',15),('specific','Category-specific due diligence',20))
CATEGORIES={'Agricultural Land':'RTC / survey boundaries, access, irrigation and land-use eligibility','Plot':'Survey, layout approval, land use and site boundaries','House':'Building approval, condition, utilities and occupancy where applicable','Apartment':'Builder/title, applicable RERA, occupancy and maintenance','Villa':'Land title, building approval, condition and utilities','Commercial':'Permitted use, occupancy, lease terms and fire safety where applicable'}
ACTIONS={'title':'Obtain title documents and encumbrance records; seek independent legal review.','approvals':'Check permissions and approvals with the relevant authority.','access':'Confirm lawful access, road width and connectivity in person.','hazards':'Review flood maps, drainage and physical site conditions.','market':'Obtain dated, independent comparable evidence for the same property type and locality.','specific':'Verify the category-specific documents and physical conditions with qualified professionals.'}
def assess(data):
    category=data.get('category')
    if category not in CATEGORIES:raise ValueError('Choose a property category')
    price=number(data['price'],1);budget=number(data['budget'],1);income=number(data['income'],1);emi=number(data['emi']);debt=number(data.get('debt',0));reference=number(data.get('reference',0))
    states=data.get('checks')
    if not isinstance(states,dict):raise ValueError('Provide checklist answers')
    factors=[];hard=[];missing=[];actions=[]
    for key,label,weight in COMMON:
        status=states.get(key,'unknown')
        if status not in ('clear','unknown','issue'):raise ValueError('Invalid checklist answer')
        if key=='market' and not reference and status=='clear':status='unknown'
        if key=='specific':label=CATEGORIES[category]
        points=None if status=='unknown' else weight if status=='issue' else 0
        factors.append(dict(key=key,label=label,status=status,weight=weight,points=points))
        if status=='unknown':missing.append(label)
        if status=='issue' and key!='market':hard.append(label)
        if status!='clear':actions.append(dict(factor=label,action=ACTIONS[key]))
    known=sum(f['points'] or 0 for f in factors);unknown=sum(f['weight'] for f in factors if f['status']=='unknown');coverage=100-unknown
    debt_ratio=(emi+debt)/income*100;premium=(price/reference-1)*100 if reference else None
    financial_flags=[]
    if price>budget:financial_flags.append('Purchase price exceeds budget')
    if debt_ratio>40:financial_flags.append('Combined monthly debt exceeds the 40% screening threshold')
    if premium is not None and premium>10:financial_flags.append('Asking price more than 10% above supplied reference')
    score=None if missing else known
    if hard:level='Critical review required';recommendation='Do not proceed until reported issues are independently resolved'
    elif missing:level='Assessment incomplete';recommendation='Complete missing evidence checks before a purchase decision'
    elif known>=30:level='High screening risk';recommendation='Investigate reported issues before proceeding'
    elif known or financial_flags:level='Moderate screening risk';recommendation='Review reported issues, affordability and negotiation options'
    else:level='Lower screening risk';recommendation='Proceed only to independent professional verification'
    return dict(score=score,known_points=known,unknown_weight=unknown,evidence_coverage=coverage,reviewed_count=6-len(missing),level=level,recommendation=recommendation,factors=factors,critical=hard,missing=missing,financial_flags=financial_flags,debt_ratio=debt_ratio,premium=premium,category_check=CATEGORIES[category],actions=actions,note='Educational self-reported screening. Weights total 100; reviewed issues add their full weight, reviewed clear answers add zero, unknowns remain unscored. Evidence coverage is weighted checklist completion, not independent verification. Financial flags are separate heuristic thresholds, not a lending decision or legal opinion.')
