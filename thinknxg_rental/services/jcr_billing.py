"""Multi-line JCR billing. Each JCR line owns its own billing periods."""
import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, get_last_day, getdate, nowdate
from thinknxg_rental.services.billing import append_taxes
from thinknxg_rental.services import contract_discount
from thinknxg_rental.services.utils import as_system, billable_units, get_settings


def get_contract_end(erection_date, included_days):
    return add_days(getdate(erection_date), max(cint(included_days),1)-1)


def get_line_returns(line):
    """[(return date, qty)] of a JCR line. A line dismantled before returns existed counts as one full return."""
    rows = []
    if line.get("parent") and line.get("name"):
        rows = frappe.get_all("JCR Return", filters={"parent": line.parent, "parenttype": "Job Completion Report", "jcr_line": line.name},
                              fields=["return_date", "return_qty"], order_by="return_date asc")
    out = [(getdate(r.return_date), flt(r.return_qty)) for r in rows]
    if not out and line.dismantle_date:
        out = [(getdate(line.dismantle_date), flt(line.job_qty) or 1)]
    return out


def plan_periods(line, today=None, on_demand=False, partial=False):
    today=getdate(today or nowdate()); erection=getdate(line.erection_date)
    contract_end=getdate(line.contract_end_date or get_contract_end(erection,line.included_days))
    dismantle=getdate(line.dismantle_date) if line.dismantle_date else None
    full_qty=flt(line.job_qty) or 1; month_basis=get_settings().month_basis; periods=[]
    basis=line.excess_rate_basis or "Daily"
    billed_upto=None  # excess already billed: never charge those days again
    if line.get("parent") and line.get("name"):
        done=[getdate(x.period_to) for x in get_schedules(line.parent,line.name) if x.billing_type!="Contract" and (x.sales_invoice or x.status!="Pending")]
        billed_upto=max(done) if done else None
    if line.contract_charge_billing=="At Contract End" and not on_demand: contract_due=min(contract_end,dismantle) if dismantle else contract_end
    else: contract_due=erection
    if today>=contract_due:
        charge=flt(line.contract_rate)*full_qty; extra=flt(line.get("additional_charges"))  # extra: one-time charge of the amendment this line was made from
        periods.append(frappe._dict(period_from=erection,period_to=contract_end,billing_type="Contract",days=date_diff(contract_end,erection)+1,contract_charge=charge,excess_charge=0,amount=charge+extra,qty=full_qty,rate=flt(line.contract_rate),additional_charges=extra))
    # jobs still out over time: a return stops the clock for its jobs from the day after its return date
    segments=[]; seg_from=erection; left=full_qty
    for d,q in sorted(get_line_returns(line),key=lambda x:x[0]):
        segments.append((seg_from,d,left)); left=left-q; seg_from=add_days(d,1)
        if left<=1e-6: left=0; break
    if left>1e-6: segments.append((seg_from,None,left))
    last=len(segments)-1
    for i,(seg_start,seg_end,qty) in enumerate(segments):
        all_back=seg_end is not None and i==last
        start=max(seg_start,add_days(contract_end,1),add_days(billed_upto,1) if billed_upto else seg_start)
        while seg_end is None or seg_end>=start:
            period_to=getdate(get_last_day(start)); final=bool(seg_end and seg_end<=period_to); part=False
            if final: period_to=seg_end
            elif today<=period_to:
                if not partial or today<start: break  # a part month is billed only when a bill-as-on date is given
                period_to=today; part=True
            units=billable_units(qty,start,period_to,basis,month_basis)
            charge=flt(units*flt(line.excess_rate),3)
            periods.append(frappe._dict(period_from=start,period_to=period_to,billing_type="Final Excess" if (final and all_back) else "Excess",days=date_diff(period_to,start)+1,contract_charge=0,excess_charge=charge,amount=charge,qty=qty,rate=flt(line.excess_rate),additional_charges=0))
            if final or part: break
            start=add_days(period_to,1)
    return periods


def get_schedules(jcr_name,line_name=None):
    filters={"jcr":jcr_name}
    if line_name: filters["jcr_line"]=line_name
    return frappe.get_all("JCR Billing Schedule",filters=filters,fields=["name","jcr","jcr_line","period_from","period_to","billing_type","amount","status","billed","sales_invoice","job_type","job_qty"],order_by="period_from asc")


def _make_schedule(doc,line,p):
    schedule=frappe.new_doc("JCR Billing Schedule")
    schedule.update({"jcr":doc.name,"jcr_line":line.name,"rental_contract":doc.rental_contract,"hire_order_contract":doc.hire_order_contract,"customer":doc.customer,"job_type":line.job_type,"job_qty":p.qty,"company":doc.company,"billing_type":p.billing_type,"status":"Pending" if flt(p.amount)>0 else "No Charge","period_from":p.period_from,"period_to":p.period_to,"days":p.days,"contract_charge":p.contract_charge,"excess_charge":p.excess_charge,"amount":p.amount,
        "contract_item":line.get("contract_item"),"hoc_amendment":line.get("hoc_amendment"),"revision_no":cint(line.get("revision_no")),
        "billing_rate":flt(p.get("rate")),"additional_charges":flt(p.get("additional_charges")),"total_amount":p.amount})
    schedule.flags.ignore_permissions=True; schedule.insert(); return schedule


def _slot(period_from,billing_type):
    return (getdate(period_from),"Contract" if billing_type=="Contract" else "Excess")


@frappe.whitelist()
def generate_jcr_billing(jcr: str, invoice: int = 1, on_demand: int = 0, as_on: str | None = None, scheduled: int = 0, due: list | None = None):
    """Create the due billing periods of a JCR. With invoice=0 only the schedules are created (they stay Pending)."""
    doc=frappe.get_doc("Job Completion Report",jcr); doc.check_permission("write")
    if doc.docstatus!=1: frappe.throw(_("Submit the JCR first"))
    created=[]; to_invoice=[]
    for line in doc.job_lines:
        schedules=get_schedules(doc.name,line.name)
        existing={}  # Excess and Final Excess are the same slot: one period starting on a given day
        for s in schedules: existing.setdefault(_slot(s.period_from,s.billing_type),[]).append(s)
        planned=set(); kept=set()
        for p in plan_periods(line,today=as_on,on_demand=cint(on_demand),partial=bool(as_on)):
            slot=_slot(p.period_from,p.billing_type); planned.add(slot)
            group=existing.get(slot) or []
            row=next((x for x in group if x.billing_type==p.billing_type),None) or (group[0] if group else None)
            if row:
                kept.add(row.name)
                if row.status=="Pending" and not row.sales_invoice:
                    if getdate(row.period_to)!=getdate(p.period_to) or flt(row.job_qty)!=flt(p.qty) or row.billing_type!=p.billing_type: frappe.db.set_value("JCR Billing Schedule",row.name,{"billing_type":p.billing_type,"job_qty":p.qty,"period_to":p.period_to,"days":p.days,"contract_charge":p.contract_charge,"excess_charge":p.excess_charge,"amount":p.amount})
                    if flt(p.amount)>0 and isinstance(due,list): due.append(row.name)
                    if flt(p.amount)>0 and cint(invoice): to_invoice.append(row.name); created.append(row.name)
                continue
            schedule=_make_schedule(doc,line,p)
            if flt(p.amount)>0:
                if isinstance(due,list): due.append(schedule.name)
                if cint(invoice): to_invoice.append(schedule.name)
                created.append(schedule.name)
        if line.dismantle_date:
            # all jobs are back: nothing is billed after the last return date. Periods made before the dismantle was
            # recorded that the plan no longer holds go (only Pending, never invoiced ones).
            end=getdate(line.dismantle_date)
            for s in schedules:
                if s.name in kept or s.billing_type=="Contract" or s.sales_invoice or cint(s.billed) or s.status not in ("Pending","No Charge"): continue
                if getdate(s.period_to)>end or _slot(s.period_from,s.billing_type) in planned:
                    frappe.delete_doc("JCR Billing Schedule",s.name,ignore_permissions=True,force=True)
    if to_invoice:
        # one Sales Invoice per JCR with all its periods (same as the manual Create Sales Invoice)
        kw={}
        if cint(scheduled):
            end=getdate(as_on) if as_on else max(getdate(d) for d in frappe.get_all("JCR Billing Schedule",filters={"name":["in",to_invoice]},pluck="period_to"))
            kw={"posting_date":end,"due_date":end}
        _create_invoice(to_invoice,**kw)
    update_jcr_progress(doc.name); return created


def _n(value):
    """Plain number for descriptions: 150, 12.5 (no trailing zeros, no exponent)."""
    return format(flt(value,2),"f").rstrip("0").rstrip(".") or "0"


def _dmy(value):
    return getdate(value).strftime("%d-%m-%Y")


def _title_text(jcr,line):
    head=f"{jcr.name} {line.job_type_name or line.job_type}"
    return f"{head} @ {line.location}" if line.location else head


def _period_rows(jcr,line,row,hoc):
    """Invoice row values for one billing period (contract or excess) of a JCR line."""
    qty=flt(row.get("job_qty")) or flt(line.job_qty) or 1
    extra=flt(row.get("additional_charges")) if row.billing_type=="Contract" else 0  # billed on its own row
    span=f"{_dmy(row.period_from)} to {_dmy(row.period_to)}"; amount=flt(row.amount)-extra; unit=flt(amount/qty,3)
    real_qty=qty; per_unit=unit
    uoms=frappe.db.get_value("Item",line.job_type,["sales_uom","stock_uom"])
    uom=(uoms[0] or uoms[1]) if uoms else None
    if abs(qty-round(qty))>1e-9 and (not uom or cint(frappe.db.get_value("UOM",uom,"must_be_whole_number"))):
        # a staged job (e.g. 0.5 of a job): ERPNext refuses a fraction of a whole-number UOM such as Nos, so the row is one charge for the same amount
        qty=1; unit=flt(amount,3)
    values={"item_code":line.job_type,"item_name":line.job_type_name,"qty":qty,"rate":unit,"project":hoc.project,"cost_center":hoc.cost_center,
            "nxg_jcr":jcr.name,"nxg_jcr_billing_schedule":row.name,"nxg_locked_rate":unit,"nxg_locked_amount":amount,
            "nxg_hoc_amendment":row.get("hoc_amendment"),"nxg_hoc_job_line":row.get("contract_item"),"nxg_revision_no":cint(row.get("revision_no"))}
    if row.billing_type=="Contract":
        values.update({"nxg_row_type":"Contract","description":f"{span}={row.days} Days","nxg_contract_from":row.period_from,"nxg_contract_to":row.period_to,
                       "nxg_contract_days":row.days,"nxg_contract_amount":amount})
    else:
        basis=line.excess_rate_basis or "Daily"
        if basis=="Daily": calc=f"{row.days} Days x {_n(line.excess_rate)}={_n(per_unit)}"
        else: calc=f"{row.days} Days @ {_n(line.excess_rate)} ({basis})={_n(per_unit)}"
        if qty!=real_qty: calc+=f" x {_n(real_qty)}={_n(amount)}"
        values.update({"nxg_row_type":"Excess","description":f"{span}={calc}","nxg_excess_days":row.days,"nxg_excess_period":span,
                       "nxg_excess_charge":unit,"nxg_excess_amount":amount})
    return values


def _create_invoice(schedule_names, posting_date=None, due_date=None):
    """One Sales Invoice for the given pending JCR billing periods, possibly of several JCRs.

    Per JCR job line the invoice carries a title row ("JCR-no item @ location") followed by one
    row per billing period. The row-level nxg_jcr / nxg_jcr_billing_schedule links tie each row
    back to its schedule; the header links are set only when there is one JCR / one schedule.
    """
    names=list(dict.fromkeys(schedule_names))
    if not names: frappe.throw(_("Nothing to invoice"))
    frappe.db.sql("select name from `tabJCR Billing Schedule` where name in %s for update",[tuple(names)])  # held until commit: a second user waits, then sees the invoice
    rows=[frappe.get_doc("JCR Billing Schedule",n) for n in names]
    for r in rows:
        r.check_permission("read")
        if r.sales_invoice: frappe.throw(_("Sales Invoice {0} already exists for this period").format(r.sales_invoice))
        if flt(r.amount)<=0 and not (r.status=="No Charge" and r.billing_type!="Contract" and cint(r.days)>0): frappe.throw(_("Nothing to invoice for {0}").format(r.name))
    if len({r.customer for r in rows})>1: frappe.throw(_("All JCRs on one invoice must belong to the same customer"))
    if len({r.company for r in rows})>1: frappe.throw(_("All JCRs on one invoice must belong to the same company"))
    by_jcr={}
    for r in rows: by_jcr.setdefault(r.jcr,[]).append(r)
    jcrs={n:frappe.get_doc("Job Completion Report",n) for n in sorted(by_jcr)}
    hocs={n:frappe.get_doc("Hire Order Contract",j.hire_order_contract) for n,j in jcrs.items()}
    for n,j in jcrs.items():
        if j.docstatus!=1: frappe.throw(_("JCR {0} is not submitted").format(n))
    if len({h.taxes_and_charges or "" for h in hocs.values()})>1: frappe.throw(_("The Hire Order Contracts of these JCRs use different tax templates. Invoice them separately."))
    first_jcr=next(iter(jcrs.values())); first_hoc=hocs[first_jcr.name]
    contracts={j.rental_contract for j in jcrs.values()}; projects={h.project for h in hocs.values()}; centers={h.cost_center for h in hocs.values()}; terms={h.payment_terms_template or "" for h in hocs.values()}
    lpos={_lpo(hocs[r.jcr],r.get("hoc_amendment")) for r in rows}
    lpo=next(iter(lpos)) if len(lpos)==1 else (None,None)
    if not posting_date:
        # manual invoices are dated at the latest billing period end, never later than today
        ends=frappe.get_all("JCR Billing Schedule",filters={"name":["in",schedule_names]},pluck="period_to")
        if ends: posting_date=min(getdate(nowdate()),max(getdate(d) for d in ends))
    si=frappe.new_doc("Sales Invoice")
    si.update({"po_no":lpo[0],"po_date":lpo[1],"company":first_jcr.company,"customer":first_jcr.customer,"set_posting_time":1 if posting_date else 0,"posting_date":getdate(posting_date) if posting_date else nowdate(),**({"set_posting_time":1} if posting_date else {}),**({"due_date":getdate(due_date)} if due_date else {}),
               "project":first_hoc.project if len(projects)==1 else None,"cost_center":first_hoc.cost_center if len(centers)==1 else None,
               "payment_terms_template":first_hoc.payment_terms_template if len(terms)==1 and not due_date else None,
               "nxg_rental_contract":first_jcr.rental_contract if len(contracts)==1 else None,
               "nxg_jcr":first_jcr.name if len(jcrs)==1 else None,
               "nxg_jcr_billing_schedule":rows[0].name if len(rows)==1 else None,
               "nxg_hoc":first_jcr.hire_order_contract if len(hocs)==1 else None,
               "nxg_hoc_amendment":rows[0].get("hoc_amendment") if len({r.get("hoc_amendment") or "" for r in rows})==1 else None,
               "nxg_hoc_job_line":rows[0].get("contract_item") if len({r.get("contract_item") or "" for r in rows})==1 else None,
               "nxg_revision_no":cint(rows[0].get("revision_no")) if len({cint(r.get("revision_no")) for r in rows})==1 else 0,
               "remarks":_("JCR {0}").format(", ".join(jcrs))})
    for n,j in jcrs.items():
        hoc=hocs[n]; mine={r.jcr_line:[] for r in by_jcr[n]}
        for r in sorted(by_jcr[n],key=lambda x:(getdate(x.period_from),x.billing_type)): mine[r.jcr_line].append(r)
        for line in j.job_lines:
            if line.name not in mine: continue
            si.append("items",{"item_code":line.job_type,"item_name":line.job_type_name,"description":_title_text(j,line),"qty":1,"rate":0,
                               "project":hoc.project,"cost_center":hoc.cost_center,"nxg_jcr":j.name,"nxg_row_type":"Title","nxg_locked_rate":0,"nxg_locked_amount":0})
            for r in mine[line.name]:
                si.append("items",_period_rows(j,line,r,hoc))
                if r.billing_type=="Contract" and flt(r.get("additional_charges"))>0:
                    si.append("items",{"item_code":line.job_type,"item_name":line.job_type_name,"qty":1,"rate":flt(r.additional_charges),"project":hoc.project,"cost_center":hoc.cost_center,
                        "description":_("Additional charges ({0})").format(r.get("hoc_amendment") or j.name),"nxg_jcr":j.name,"nxg_jcr_billing_schedule":r.name,"nxg_row_type":"Contract",
                        "nxg_locked_rate":flt(r.additional_charges),"nxg_locked_amount":flt(r.additional_charges),"nxg_contract_from":r.period_from,"nxg_contract_to":r.period_to,
                        "nxg_hoc_amendment":r.get("hoc_amendment"),"nxg_hoc_job_line":r.get("contract_item"),"nxg_revision_no":cint(r.get("revision_no"))})
        missing=set(mine)-{l.name for l in j.job_lines}
        if missing: frappe.throw(_("JCR Job Line {0} not found").format(", ".join(missing)))
    # the discount agreed on each Hire Order Contract, shared over its invoices (services/contract_discount.py)
    gross_by_hoc={}
    for it in si.items:
        if it.get("nxg_jcr") and it.get("nxg_row_type")!="Title": gross_by_hoc[jcrs[it.nxg_jcr].hire_order_contract]=gross_by_hoc.get(jcrs[it.nxg_jcr].hire_order_contract,0)+flt(it.qty)*flt(it.rate)
    for hoc_name,amount in contract_discount.apply_hoc(si,gross_by_hoc,hocs_by_name:={h.name:h for h in hocs.values()}).items():
        last=[it for it in si.items if it.get("nxg_jcr") and it.get("nxg_row_type")!="Title" and jcrs[it.nxg_jcr].hire_order_contract==hoc_name][-1]
        last.nxg_contract_discount=amount
    append_taxes(si,"Sales Taxes and Charges Template",first_hoc.taxes_and_charges); si.flags.ignore_permissions=True
    with as_system():
        si.insert()
        if due_date:
            frappe.db.set_value("Sales Invoice",si.name,"due_date",getdate(due_date),update_modified=False)
            frappe.db.sql("update `tabPayment Schedule` set due_date=%s where parent=%s and parenttype='Sales Invoice'",(getdate(due_date),si.name))
            si.reload()
        # each period's share of the invoice's VAT and total (the total is after any contract discount)
        tax_ratio=flt(si.total_taxes_and_charges)/flt(si.total) if flt(si.total) else 0
        total_ratio=flt(si.grand_total)/flt(si.total) if flt(si.total) else 1
        for r in rows: frappe.db.set_value("JCR Billing Schedule",r.name,{"sales_invoice":si.name,"status":"Invoiced" if flt(r.amount)>0 else r.status,"billed":1,
            "tax_amount":flt(flt(r.amount)*tax_ratio,2),"total_amount":flt(flt(r.amount)*total_ratio,2)})
    if cint(get_settings().auto_submit_sales_invoice): si.submit()
    for n in jcrs: update_jcr_progress(n)
    return si.name


@frappe.whitelist()
def make_sales_invoice(schedule: str, posting_date: str | None = None, due_date: str | None = None):
    """Invoice a single billing period (used by the schedule form and the daily job)."""
    return _create_invoice([schedule],posting_date,due_date)


@frappe.whitelist()
def get_combinable_jcrs(jcr: str):
    """Other open JCRs of the same customer and company that can share one invoice."""
    doc=frappe.get_doc("Job Completion Report",jcr); doc.check_permission("read")
    rows=frappe.get_all("Job Completion Report",filters={"docstatus":1,"customer":doc.customer,"company":doc.company,"name":["!=",jcr],"status":["!=","Cancelled"]},
                        fields=["name","status","rental_contract","hire_order_contract"],order_by="creation asc")
    pending={r.jcr:r for r in frappe.db.sql("""select s.jcr as jcr, count(*) as periods, sum(s.amount) as amount from `tabJCR Billing Schedule` s
        left join `tabSales Invoice` si on si.name=s.sales_invoice
        where s.jcr in %s and ((s.status='Pending' and ifnull(s.sales_invoice,'')='') or si.docstatus=0) group by s.jcr""",[tuple(r.name for r in rows) or ("",)],as_dict=True)}
    for r in rows:
        p=pending.get(r.name); r.pending_periods=p.periods if p else 0; r.pending_amount=flt(p.amount) if p else 0
    # a Completed JCR is listed only while it still has periods to invoice
    return [r for r in rows if r.status!="Completed" or r.pending_periods]


@frappe.whitelist()
def make_combined_invoice(jcrs: str, bill_upto: str | None = None):
    """Create the due billing periods of the given JCRs (without invoicing them one by one) and put
    every pending period on a single Sales Invoice."""
    names=list(dict.fromkeys(frappe.parse_json(jcrs) or []))
    if not names: frappe.throw(_("Select at least one JCR"))
    upto=getdate(bill_upto) if bill_upto else getdate(get_last_day(nowdate()))  # excess is billed up to this date: month end unless a date is chosen
    late=frappe.get_all("Job Completion Report Line",filters={"parent":["in",names],"parenttype":"Job Completion Report","erection_date":[">",str(upto)]},fields=["parent","idx","erection_date"],order_by="parent asc, idx asc")
    if late:
        from frappe.utils import formatdate
        frappe.throw(_("Bill Up To {0} is before the Erection Date of these job lines:").format(formatdate(upto))+"<br>"+"<br>".join(_("{0}, row {1}: erected {2}").format(r.parent,r.idx,formatdate(r.erection_date)) for r in late),title=_("Bill Up To is before Erection Date"))
    _release_draft_invoices(names)
    for n in names:
        frappe.get_doc("Job Completion Report",n).check_permission("write")
        generate_jcr_billing(n,invoice=0,on_demand=1,as_on=str(upto))  # excess runs to the chosen date (month end by default), never to today
    pending=frappe.get_all("JCR Billing Schedule",filters={"jcr":["in",names],"status":"Pending","amount":[">",0]},fields=["name","sales_invoice","billing_type","period_to"])
    pending=[r.name for r in pending if not r.sales_invoice and (r.billing_type=="Contract" or getdate(r.period_to)<=upto)]
    if not pending: frappe.throw(_("No billing period is due for the selected JCRs."))
    free=frappe.get_all("JCR Billing Schedule",filters={"jcr":["in",names],"status":"No Charge","billing_type":["in",["Excess","Final Excess"]],"days":[">",0]},fields=["name","sales_invoice","period_to"])
    free=[r.name for r in free if not r.sales_invoice and getdate(r.period_to)<=upto]
    return _create_invoice(pending+free,posting_date=min(getdate(nowdate()),upto) if bill_upto else None)


def _release_draft_invoices(names):
    """Draft Sales Invoices holding periods of the selected JCRs are deleted and their periods go back to
    Pending, so they land on the new combined invoice. Submitted invoices are never touched. A draft that
    also holds a JCR which is not selected is left alone and the user is told."""
    names=tuple(names)
    for n in names: frappe.get_doc("Job Completion Report",n).check_permission("write")
    drafts=frappe.db.sql_list("""select distinct s.sales_invoice from `tabJCR Billing Schedule` s
        join `tabSales Invoice` si on si.name=s.sales_invoice
        where s.jcr in %s and si.docstatus=0""",[names])
    for inv in drafts:
        others=frappe.db.sql_list("select distinct jcr from `tabJCR Billing Schedule` where sales_invoice=%s and jcr not in %s",(inv,names))
        if others: frappe.throw(_("Draft invoice {0} also holds {1}. Tick those JCRs as well, or deal with that draft first.").format(inv,", ".join(others)))
    released=set()
    for inv in drafts:
        released.update(frappe.db.sql_list("select distinct jcr from `tabJCR Billing Schedule` where sales_invoice=%s",inv))
        frappe.db.sql("update `tabJCR Billing Schedule` set sales_invoice=null, billed=0, status=if(amount>0,'Pending',status) where sales_invoice=%s",inv)
        frappe.delete_doc("Sales Invoice",inv,ignore_permissions=True)
    # the periods are Pending again, so a JCR that was marked Completed because of this draft is open again
    for n in released: update_jcr_progress(n)


def update_jcr_progress(jcr_name):
    doc=frappe.get_doc("Job Completion Report",jcr_name)
    if doc.docstatus!=1: return
    today=getdate(nowdate()); all_done=True; any_excess=False; any_dismantled=False; total=0; max_upto=None
    for line in doc.job_lines:
        erection=getdate(line.erection_date); end=getdate(line.contract_end_date); dismantle=getdate(line.dismantle_date) if line.dismantle_date else None
        upto=dismantle or max(today,erection); line.actual_days=max(date_diff(upto,erection)+1,0); line.excess_days=max(date_diff(upto,end),0)
        schedules=get_schedules(doc.name,line.name); settled=[s for s in schedules if s.status in ("Invoiced","No Charge")]
        total+=sum(flt(s.amount) for s in schedules if s.status=="Invoiced")
        billed_upto=max((getdate(s.period_to) for s in settled),default=None); line.billed_upto=billed_upto; line.total_billed_amount=sum(flt(s.amount) for s in schedules if s.status=="Invoiced")
        contract_done=any(s.billing_type=="Contract" and s.status in ("Invoiced","No Charge") for s in schedules)
        if dismantle:
            any_dismantled=True; done=contract_done and billed_upto and billed_upto>=max(dismantle,end) and all(s.status!="Pending" for s in schedules); line.status="Completed" if done else "Dismantled"; all_done &= done
        else:
            line.status="In Excess" if today>end else "Within Contract"; any_excess |= line.status=="In Excess"; all_done=False
        line.db_update()
    if all_done and doc.job_lines: status="Completed"
    elif any_dismantled: status="Dismantled"
    elif any_excess: status="In Excess"
    else: status="Within Contract"
    doc.db_set({"status":status,"total_billed_amount":total,"billed_upto":max((getdate(r.billed_upto) for r in doc.job_lines if r.billed_upto),default=None)},update_modified=False); doc.notify_update()


def run_daily_jcr_billing():
    settings=get_settings(); today=getdate(nowdate())
    before=settings.get("jcr_bill_days_before"); before=7 if before in (None,"") else cint(before)
    month_end=getdate(get_last_day(today))
    month_end_run=bool(cint(settings.get("jcr_bill_before_month_end"))) and today==add_days(month_end,-before)
    if not cint(settings.auto_generate_jcr_billing) and not month_end_run: return
    as_on=str(month_end) if month_end_run else str(add_days(today,-today.day))  # month-end run bills the whole month as on its last day
    if cint(settings.get("consolidate_auto_invoices_by_customer")): return _run_combined(as_on)
    for name in frappe.get_all("Job Completion Report",filters={"docstatus":1,"status":["not in",["Completed","Cancelled"]]},pluck="name"):
        try: generate_jcr_billing(name,as_on=as_on,scheduled=1); frappe.db.commit()
        except Exception: frappe.db.rollback(); frappe.log_error(title=f"JCR billing failed for {name}",message=frappe.get_traceback())


def _lpo(hoc, amendment=None):
    """(Customer Reference / LPO, LPO date) that applies to a billing row: the amendment's own when it has one, else the contract's."""
    if amendment:
        ref, on = frappe.db.get_value("Hire Order Contract Amendment", amendment, ["customer_reference", "amended_lpo_date"])
        if ref:
            return ref, on or hoc.customer_reference_date
    return hoc.customer_reference or None, hoc.customer_reference_date



def _run_combined(as_on):
    """Scheduler with 'Combine JCRs': periods of every open JCR first, then one Sales Invoice per customer, company and tax template."""
    end=getdate(as_on); ok=[]; due=[]
    for name in frappe.get_all("Job Completion Report",filters={"docstatus":1,"status":["not in",["Completed","Cancelled"]]},pluck="name"):
        try: d=[]; generate_jcr_billing(name,invoice=0,as_on=as_on,due=d); frappe.db.commit(); ok.append(name); due.extend(d)
        except Exception: frappe.db.rollback(); frappe.log_error(title=f"JCR billing failed for {name}",message=frappe.get_traceback())
    if not due: return
    rows=frappe.get_all("JCR Billing Schedule",filters={"name":["in",due],"status":"Pending","amount":[">",0]},fields=["name","jcr","customer","company","sales_invoice","billing_type","period_to"])
    tax={}; groups={}
    for r in rows:
        if r.sales_invoice: continue
        if r.jcr not in tax:
            hoc=frappe.db.get_value("Job Completion Report",r.jcr,"hire_order_contract")
            tax[r.jcr]=frappe.db.get_value("Hire Order Contract",hoc,"taxes_and_charges") or ""
        groups.setdefault((r.customer,r.company,tax[r.jcr]),[]).append(r.name)
    for key,names in groups.items():
        try: _create_invoice(names,posting_date=end,due_date=end); frappe.db.commit()
        except Exception: frappe.db.rollback(); frappe.log_error(title=f"Combined JCR invoice failed for {key[0]}",message=frappe.get_traceback())
