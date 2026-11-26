"""City asking-price range assumptions, not verified transaction prices.
Sources checked 2026-11-25: https://mrhomez.com/real-estate/karnataka
https://www.magicbricks.com/blog/amp/emerging-tier-2-cities-in-karnataka-to-invest/142812.html
https://housing.com/price-trends/property-rates-for-buy-in-karnataka_india-P5seu8oxe602d3cph
The latter provides indicative apartment and independent-house observations;
for sparse samples the model retains broad assumptions, not exact valuations.
"""
# City-level planning ranges (INR/sqft); not official prices.
PLOTS={'Bengaluru':(5000,20000),'Mysuru':(4000,9000),'Hubballi (Urban)':(2500,6000),'Dharwad':(2500,6000),'Ballari':(1500,4500),'Mangaluru':(3000,8000),'Belagavi':(2500,6000),'Davanagere':(1500,4500),'Kalaburagi':(1500,4500),'Shivamogga':(2000,5000),'Tumakuru':(2000,5500)}
APARTMENTS={'Bengaluru':(6000,25000),'Mysuru':(5000,8000),'Hubballi (Urban)':(4000,6500),'Dharwad':(4000,6500),'Mangaluru':(5000,8500),'Belagavi':(4000,6500)}
# Broad model assumptions centered on indicative portal averages, not observed range.
HOUSE_ANCHORS={'Bengaluru':11000,'Mysuru':9700,'Hubballi (Urban)':6500,'Dharwad':9500,'Belagavi':5700,'Ballari':8200,'Kalaburagi':4200,'Davanagere':7400,'Shivamogga':9400,'Tumakuru':14000,'Udupi':4600,'Chikkamagaluru':5700}
DISTRICT_PROXY={'Bengaluru Urban':'Bengaluru','Dakshina Kannada':'Mangaluru','Dharwad':'Dharwad'}

def model_rate(district,taluk,village,category,base_rate,locid,n):
    # Never apply a city range indiscriminately to villages or other taluks.
    city = (taluk if taluk else DISTRICT_PROXY.get(district,district)) if not village else (taluk if village==taluk else None)
    if city=='Bengaluru' and district!='Bengaluru Urban':city=None
    if category=='Plot':bounds=PLOTS.get(city)
    elif category=='Apartment':bounds=APARTMENTS.get(city)
    elif category=='House' and city in HOUSE_ANCHORS:
        a=HOUSE_ANCHORS[city];bounds=(a*.6,a*1.4)
    else:bounds=None
    if bounds:
        lo,hi=bounds
        # 50 monotonically increasing configurations, stable across queries.
        return lo+(hi-lo)*n/49
    return base_rate*(90+locid%21+n*2)/100
