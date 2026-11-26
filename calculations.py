import math, statistics

def number(x, low=0, high=1e12):
    n=float(x)
    if not math.isfinite(n) or not low <= n <= high: raise ValueError('Value outside permitted range')
    return n

def quantile(a,p):
    a=sorted(a); k=(len(a)-1)*p; i=int(k); return a[i]+(a[min(i+1,len(a)-1)]-a[i])*(k-i)

def describe(values):
    a=[float(x) for x in values if x is not None and math.isfinite(float(x)) and float(x)>0]
    if not a:return {'count':0,'mean':None,'median':None,'q1':None,'q3':None,'min':None,'max':None,'sd':None,'outliers':0}
    q1,q3=quantile(a,.25),quantile(a,.75); w=q3-q1
    return dict(count=len(a),mean=statistics.mean(a),median=statistics.median(a),q1=q1,q3=q3,min=min(a),max=max(a),sd=statistics.pstdev(a),outliers=sum(x<q1-1.5*w or x>q3+1.5*w for x in a))

def finance(d):
    price=number(d['price'],1); down=number(d['down'],0,price); rate=number(d['rate'],0,40); years=int(number(d['years'],1,40)); income=number(d['income'],1); fees=number(d.get('fees',0),0,30); rent=number(d.get('rent',0)); expenses=number(d.get('expenses',0)); extra=number(d.get('extra',0)); growth=number(d.get('growth',8),-50,50)
    if float(d['years'])!=years:raise ValueError('Use whole years')
    loan=price-down;n=years*12
    def emi(r):
        r=r/1200
        return loan*r/(-math.expm1(-n*math.log1p(r))) if r else loan/n
    payment=emi(rate);balance=loan; interest=0;rows=[];annual=[]
    for m in range(1,n+1) if loan else ():
        i=balance*rate/1200; principal=min(balance,max(0,payment-i+extra));balance=max(0,balance-principal);interest+=i;rows.append(dict(month=m,payment=principal+i,interest=i,principal=principal,balance=balance))
        if balance<.01:break
    for start in range(0,len(rows),12):
        chunk=rows[start:start+12];annual.append(dict(year=start//12+1,payment=sum(r['payment'] for r in chunk),interest=sum(r['interest'] for r in chunk),balance=chunk[-1]['balance']))
    cost=price*(1+fees/100);future=price*(1+growth/100)**years;net=(rent-expenses)*12
    return dict(loan=loan,emi=payment,interest=interest,interest_saved=max(0,payment*n-loan-interest),months=len(rows) if loan else 0,upfront=down+price*fees/100,affordability=payment/income*100,stress=emi(rate+2)/income*100,stress_emi=emi(rate+2),yield_pct=net/cost*100,future=future,roi=(future-cost+net*years)/cost*100,annual=annual,monthly=rows,break_even_years=cost/net if net>0 else None)

def decision(d):
    price=number(d['price'],1);budget=number(d['budget'],1);income=number(d['income'],1);emi=number(d['emi']);reference=number(d.get('reference',0)); docs=d.get('docs') is True; evidence=d.get('evidence') is True
    factors={'Budget fit':min(100,budget/price*100),'Affordability':100 if emi==0 else min(100,.35*income/emi*100),'Price comparison':min(100,reference/price*100) if reference else 0,'Due diligence':100 if docs else 0}
    score=round(sum(v*w for v,w in zip(factors.values(),[.25,.30,.25,.20])))
    advice='Investigate further' if not docs or not evidence or not reference else ('Wait / renegotiate' if price>budget or emi/income>.4 or price>reference*1.10 else 'Consider buying' if score>=75 else 'Wait / renegotiate')
    return dict(score=score,factors=factors,advice=advice,target=min(budget,reference) if reference else budget,notes='Heuristic, not a prediction. Documents and market evidence override the score. Self-reported checks are not verified.')
