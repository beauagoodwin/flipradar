"""Reviewed exact-bundle price leads. No automated purchases or sold-data scraping."""
def bundle_leads(data, watch, now, settings):
    import monitor as m
    if not isinstance(data,dict) or data.get("schema_version")!=1:return []
    stamp=m.timestamp(data.get("checked_at"))
    if stamp is None or not -60<=now.timestamp()-stamp<=36*3600:return []
    out={}
    if not isinstance(data.get("items"),list):return []
    for row in data["items"]:
        if not isinstance(row,dict):continue
        q=row.get("quantity")
        if type(q) is not int or not 2<=q<=6:continue
        p=next((p for p in watch["products"] if p["id"]==row.get("listing_id")),None)
        if not p or not m.brand_ok(p["name"]) or not m.direct_retail_url(p["url"]):continue
        if row.get("seller_verified") is not True or row.get("seller_name")!=p["retailer"] or row.get("currency")!="USD":continue
        if not all(isinstance(row.get(k),str) and row[k].strip() for k in ("fulfillment_evidence","evidence")):continue
        price=m.money(row.get("unit_price")); inbound=m.nonnegative(row.get("inbound_total")); outbound=m.nonnegative(row.get("outbound_total"))
        if price is None or inbound is None or outbound is None or price>p["max_price"]:continue
        landed=(price*q+inbound)*(1+settings["purchase_tax"])
        if landed>min(20,settings["budget"]) or landed/q>settings["max_unit_cost"]:continue
        pid=p["product_id"]; key=pid+"--bundle-"+str(q)
        rows=[]
        if not isinstance(row.get("sales"),list):continue
        for x in row["sales"]:
            if not isinstance(x,dict):continue
            if x.get("product_id")!=pid or type(x.get("quantity")) is not int or x["quantity"]!=q:continue
            if not all(x.get(k) is True for k in ("verified","exact_match","completed","sealed")) or not m.valid_comp_price(x,allow_floor=True):continue
            if x.get("condition")!="new" or x.get("currency")!="USD":continue
            rows.append({**x,"product_id":key})
        comps=m.sales_details({"id":key,"product_id":key},rows,settings,now.date())
        if not m.demand_passes(comps,settings,now.date()):continue
        s={**settings,"min_profit":12,"max_unit_cost":20}
        econ=m.economics({"inbound":inbound,"outbound":max(outbound,settings["min_outbound_shipping"]),"max_price":20},price*q,[x["gross_usd"] for x in comps],s,m.recent_count(comps,s,now.date()))
        if not econ.get("profitable"):continue
        lead={**p,"product_id":key,"name":p["name"]+" — "+str(q)+"-pack","price":price,"quantity":q,"stock":"unknown","economics":econ,"sales":comps,"evidence":m.safe_label(row["evidence"]+"; "+row["fulfillment_evidence"],350)}
        old=out.get(key)
        if old is None or econ["profit"]>old["economics"]["profit"]:out[key]=lead
    return list(out.values())
