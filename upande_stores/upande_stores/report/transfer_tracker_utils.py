import frappe
from frappe.utils import cint, flt, get_datetime, getdate
from frappe.utils.nestedset import get_descendants_of

FLOWER_ITEM_GROUP_ROOTS = (
	"Cut Flowers",
	"Roses",
	"Flowers Purchased (Sprays & Carnations)",
)

CLOSED_STATUS = "Closed – Sold/Issued from Transit"


def get_flower_item_groups():
	"""Flower root item groups that exist, plus all their descendants."""
	groups = []
	for root in FLOWER_ITEM_GROUP_ROOTS:
		if not frappe.db.exists("Item Group", root):
			continue
		groups.append(root)
		groups.extend(get_descendants_of("Item Group", root, ignore_permissions=True))
	return list(dict.fromkeys(groups))


def get_item_group_with_descendants(item_group):
	"""The given Item Group plus all of its descendants."""
	if not item_group:
		return []
	groups = [item_group]
	groups.extend(get_descendants_of("Item Group", item_group, ignore_permissions=True))
	return list(dict.fromkeys(groups))


def get_transit_warehouses(company=None):
	filters = {"warehouse_type": "Transit"}
	if company:
		filters["company"] = company
	return frappe.get_all("Warehouse", filters=filters, pluck="name")


def get_ageing_bucket(days):
	days = cint(days)
	if days <= 2:
		return "0-2"
	if days <= 7:
		return "3-7"
	if days <= 14:
		return "8-14"
	return "15+"


def get_days_in_transit(posting_date, balance, last_outflow_date, as_of):
	start = getdate(posting_date)
	if flt(balance, 6) > 0:
		return (getdate(as_of) - start).days
	if not last_outflow_date:
		return 0
	return (getdate(last_outflow_date) - start).days


def get_status(sent, received, sold_issued=0, draft=0):
	sent, received = flt(sent, 6), flt(received, 6)
	sold_issued, draft = flt(sold_issued, 6), flt(draft, 6)

	if sold_issued > 0 and received < sent and flt(received + sold_issued, 6) >= sent:
		return CLOSED_STATUS
	if received > sent:
		return "Over Received"
	if received == sent:
		return "Fully Received"
	status = "Partially Received" if received > 0 else "Not Received"
	if draft > 0:
		status += " (Draft Receipt Pending)"
	return status


def to_row_uom(stock_qty, conversion_factor):
	return flt(stock_qty) / (flt(conversion_factor) or 1)


def fifo_allocate(sends, outflows):
	"""Allocate outflows to sends first-in-first-out for one (warehouse, item) key.

	Both lists must be chronologically sorted. An outflow is only allocated to
	sends posted at or before it; unallocatable quantity is dropped.
	"""
	remaining = [flt(s["qty"], 6) for s in sends]
	send_times = [get_datetime(s["posting_datetime"]) for s in sends]
	result = {}

	for outflow in outflows:
		left = flt(outflow["qty"], 6)
		out_time = get_datetime(outflow["posting_datetime"])
		for i, send in enumerate(sends):
			if left <= 0:
				break
			if remaining[i] <= 0 or send_times[i] > out_time:
				continue
			take = min(left, remaining[i])
			remaining[i] = flt(remaining[i] - take, 6)
			left = flt(left - take, 6)
			result.setdefault(send["name"], []).append({**outflow, "qty": take})

	return result
