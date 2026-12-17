"""Return inspection recorded on the Hire Off-Hire Note.

The inspection result (Repairable, Beyond Repair, and the Inspected ticks) is entered on the note. Rows
that are inspected on the note send their stock straight to good stock, repair and scrap in the note's own stock
entry and complete the inspection: no Rental Return Inspection is made for them. Rows left uninspected still go
to the inspection warehouse, the note stays Inspection Pending, and the Rental Return Inspection (which now
covers only those rows) completes it, as before.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_off_hire_inspection

It reuses the fixtures of the multi-warehouse tests (own warehouses at three locations); their own tests are not run here.
"""
import frappe
from frappe.utils import flt

from thinknxg_rental.thinknxg_rental.doctype.hire_delivery_order.hire_delivery_order import get_dispatch_items
from thinknxg_rental.thinknxg_rental.doctype.hire_off_hire_note.hire_off_hire_note import make_damage_settlement, make_inspection
from thinknxg_rental.tests import test_multi_warehouse as tmw
from thinknxg_rental.tests.test_multi_warehouse import bin_qty


class TestOffHireInspection(tmw.TestMultiWarehouse):
	def setUp(self):
		super().setUp()
		old = frappe.db.get_single_value("Rental Settings", "inspection_required")
		frappe.db.set_single_value("Rental Settings", "inspection_required", 1)
		frappe.clear_cache(doctype="Rental Settings")
		self.addCleanup(self._restore, old)
		self.settings = frappe.get_cached_doc("Rental Settings")

	def _restore(self, old):
		frappe.db.set_single_value("Rental Settings", "inspection_required", old)
		frappe.clear_cache(doctype="Rental Settings")

	# ------------------------------------------------------------------ fixtures
	def on_site(self, qty, stock=None, inspection=1):
		"""A fresh item, its contract and delivery: qty is at the customer's site."""
		item = self.item(stock or {self.kochi: qty}, inspection=inspection)
		rc, _site = self.contract([(item, qty)])
		res = self.reserve(rc, default=self.kochi)
		self.deliver(rc, get_dispatch_items(rc, res), res)
		return item, rc

	def inspections(self, note):
		return frappe.get_all("Rental Return Inspection", filters={"hire_off_hire_note": note, "docstatus": 1},
			fields=["name", "total_good_qty", "total_repairable_qty", "total_damaged_qty", "stock_entry"])

	def note_state(self, note):
		return frappe.db.get_value("Hire Off-Hire Note", note, ["status", "inspection_status", "docstatus"], as_dict=True)

	# ------------------------------------------------------------------ all good, one tick
	def test_all_returned_good_ticks_every_row_and_completes(self):
		item, rc = self.on_site(20)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 20}], submit=False)
		oh.all_returned_good = 1
		oh.save()
		oh.submit()
		self.assertTrue(all(d.inspection_completed for d in oh.items))
		self.assertEqual((oh.items[0].good_qty, oh.items[0].repairable_qty, oh.items[0].beyond_repair_qty), (20, 0, 0))
		state = self.note_state(oh.name)
		self.assertEqual((state.status, state.inspection_status), ("Completed", "Completed"))
		self.assertEqual(self.inspections(oh.name), [])
		# inspected and back in the yard it came from; nothing left under inspection
		self.assertEqual((bin_qty(item, self.kochi), bin_qty(item, self.settings.inspection_warehouse)), (20, 0))

	def test_ticking_all_good_clears_repairable_and_beyond_repair(self):
		item, rc = self.on_site(10)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10, "repairable_qty": 3}], submit=False)
		oh.all_returned_good = 1
		oh.save()
		self.assertEqual((oh.items[0].repairable_qty, oh.items[0].good_qty), (0, 10))

	# ------------------------------------------------------------------ result recorded on the note
	def test_recorded_result_goes_to_good_repair_and_scrap_without_double_counting(self):
		item, rc = self.on_site(20)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 20, "repairable_qty": 3, "beyond_repair_qty": 2}])
		d = oh.items[0]
		self.assertEqual((d.good_qty, d.inspection_completed), (15, 1))
		# Repairable and Beyond Repair are inside Returned
		self.assertEqual((oh.total_returned_qty, oh.off_hire_type), (20, "Full"))
		self.assertEqual(self.inspections(oh.name), [])
		s = self.settings
		self.assertEqual((bin_qty(item, self.kochi), bin_qty(item, s.repair_warehouse), bin_qty(item, s.scrap_warehouse),
			bin_qty(item, s.inspection_warehouse)), (15, 3, 2, 0))
		self.assertEqual(self.note_state(oh.name).status, "Completed")

	def test_lost_stays_outside_returned(self):
		item, rc = self.on_site(20)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 15, "lost_qty": 5,
			"repairable_qty": 3, "beyond_repair_qty": 2}])
		self.assertEqual((oh.total_returned_qty, oh.total_lost_qty, oh.items[0].good_qty), (15, 5, 10))
		self.assertEqual(self.inspections(oh.name), [])
		# the damage settlement takes Lost, Repairable and Beyond Repair from the note itself
		settlement = make_damage_settlement(oh.name)
		self.assertEqual(sorted((r.classification, r.qty) for r in settlement.items),
			[("Beyond Repair", 2), ("Lost", 5), ("Repairable", 3)])

	def test_more_than_returned_or_than_at_site_is_refused(self):
		item, rc = self.on_site(10)
		with self.assertRaises(frappe.ValidationError):
			self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 5, "repairable_qty": 3, "beyond_repair_qty": 3}])
		with self.assertRaises(frappe.ValidationError):
			self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 5, "repairable_qty": -1}])
		with self.assertRaises(frappe.ValidationError):
			self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 9, "lost_qty": 2}])

	def test_item_that_needs_no_inspection_cannot_carry_a_repair_quantity(self):
		item, rc = self.on_site(10, inspection=0)
		with self.assertRaises(frappe.ValidationError):
			self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10, "repairable_qty": 1}])
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10}])
		self.assertEqual((self.note_state(oh.name).status, self.inspections(oh.name)), ("Completed", []))

	# ------------------------------------------------------------------ no result entered: still pending
	def test_nothing_ticked_stays_inspection_pending(self):
		item, rc = self.on_site(12)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 12}])
		state = self.note_state(oh.name)
		self.assertEqual((state.status, state.inspection_status), ("Inspection Pending", "Pending"))
		self.assertEqual(self.inspections(oh.name), [])
		self.assertEqual(bin_qty(item, self.settings.inspection_warehouse), 12)
		# the manual inspection works as before: all good unless changed
		ri = make_inspection(oh.name)
		self.assertEqual((ri.items[0].good_qty, ri.items[0].repairable_qty, ri.items[0].damaged_qty), (12, 0, 0))
		ri.insert()
		ri.submit()
		self.assertEqual(self.note_state(oh.name).status, "Completed")

	def test_a_row_not_ticked_keeps_the_note_pending(self):
		a = self.item({self.kochi: 5}, inspection=1)
		b = self.item({self.kochi: 10}, inspection=1)
		rc, _s = self.contract([(a, 5), (b, 10)])
		res = self.reserve(rc, default=self.kochi)
		self.deliver(rc, get_dispatch_items(rc, res), res)
		oh = self.off_hire(rc, [
			{"item_code": a, "ownership": "Own", "returned_qty": 5, "inspection_completed": 1},
			{"item_code": b, "ownership": "Own", "returned_qty": 10},
		])
		self.assertEqual(self.note_state(oh.name).inspection_status, "Pending")
		self.assertEqual(self.inspections(oh.name), [])

	# ------------------------------------------------------------------ rows split over warehouses
	def test_result_follows_the_rows_split_by_delivery_warehouse(self):
		item = self.item({self.kochi: 10, self.calicut: 10}, inspection=1)
		rc, _site = self.contract([(item, 20)])
		res = self.reserve(rc, default=self.kochi)
		self.deliver(rc, get_dispatch_items(rc, res), res)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 20, "repairable_qty": 5, "beyond_repair_qty": 6}])
		self.assertEqual(len(oh.items), 2)
		self.assertEqual((sum(d.returned_qty for d in oh.items), sum(d.repairable_qty for d in oh.items),
			sum(d.beyond_repair_qty for d in oh.items), sum(d.good_qty for d in oh.items)), (20, 5, 6, 9))
		self.assertTrue(all(d.inspection_completed for d in oh.items))
		self.assertEqual(self.inspections(oh.name), [])
		s = self.settings
		self.assertEqual((bin_qty(item, s.repair_warehouse), bin_qty(item, s.scrap_warehouse), bin_qty(item, self.kochi) + bin_qty(item, self.calicut)),
			(5, 6, 9))

	# ------------------------------------------------------------------ partial and repeated returns
	def test_partial_returns_accumulate_without_counting_twice(self):
		item, rc = self.on_site(20)
		first = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 8, "beyond_repair_qty": 2}], days_ago=6)
		self.assertEqual((first.off_hire_type, first.items[0].pending_qty), ("Partial", 12))
		second = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10, "repairable_qty": 4, "lost_qty": 2}], days_ago=4)
		self.assertEqual((second.off_hire_type, second.items[0].at_site_qty, second.items[0].pending_qty), ("Full", 12, 0))
		s = self.settings
		self.assertEqual((bin_qty(item, self.kochi), bin_qty(item, s.repair_warehouse), bin_qty(item, s.scrap_warehouse)), (12, 4, 2))
		self.assertEqual((self.inspections(first.name), self.inspections(second.name)), ([], []))
		# more than what is left at site is refused, whatever the inspection result says
		with self.assertRaises(frappe.ValidationError):
			self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 1}], days_ago=3)

	# ------------------------------------------------------------------ duplicate processing
	def test_inspected_note_is_not_inspected_again(self):
		item, rc = self.on_site(10)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10, "beyond_repair_qty": 1}])
		self.assertEqual(self.note_state(oh.name).inspection_status, "Completed")
		self.assertEqual(self.inspections(oh.name), [])
		# nothing is pending, so neither the button nor the API makes an inspection, and the stock moved once
		with self.assertRaises(frappe.ValidationError):
			make_inspection(oh.name)
		self.assertEqual((bin_qty(item, self.settings.scrap_warehouse), bin_qty(item, self.kochi)), (1, 9))

	def test_mixed_note_inspection_covers_only_the_rows_left(self):
		a = self.item({self.kochi: 5}, inspection=1)
		b = self.item({self.kochi: 10}, inspection=1)
		rc, _s = self.contract([(a, 5), (b, 10)])
		res = self.reserve(rc, default=self.kochi)
		self.deliver(rc, get_dispatch_items(rc, res), res)
		oh = self.off_hire(rc, [
			{"item_code": a, "ownership": "Own", "returned_qty": 5, "repairable_qty": 2},
			{"item_code": b, "ownership": "Own", "returned_qty": 10},
		])
		self.assertEqual(self.note_state(oh.name).inspection_status, "Pending")
		s = self.settings
		# the inspected row is already in repair / good stock; the other waits in the inspection warehouse
		self.assertEqual((bin_qty(a, s.repair_warehouse), bin_qty(a, self.kochi), bin_qty(a, s.inspection_warehouse)), (2, 3, 0))
		self.assertEqual(bin_qty(b, s.inspection_warehouse), 10)
		ri = make_inspection(oh.name)
		self.assertEqual([r.item_code for r in ri.items], [b])
		ri.insert()
		ri.submit()
		self.assertEqual(self.note_state(oh.name).status, "Completed")
		self.assertEqual((bin_qty(a, s.repair_warehouse), bin_qty(b, self.kochi), bin_qty(b, s.inspection_warehouse)), (2, 10, 0))
		settlement = make_damage_settlement(oh.name)
		self.assertEqual([(r.item_code, r.classification, r.qty) for r in settlement.items], [(a, "Repairable", 2)])

	def test_a_legacy_inspection_is_left_alone(self):
		"""A note submitted before this change (no inspected row) still takes its inspection the old way, once."""
		item, rc = self.on_site(8)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 8}])
		frappe.db.set_value("Hire Off-Hire Item", {"parent": oh.name}, "inspected_in_note", 0)
		ri = make_inspection(oh.name)
		ri.items[0].good_qty, ri.items[0].repairable_qty = 6, 2
		ri.insert()
		ri.submit()
		with self.assertRaises(frappe.ValidationError):
			make_inspection(oh.name)
		s = self.settings
		self.assertEqual((bin_qty(item, self.kochi), bin_qty(item, s.repair_warehouse)), (6, 2))
		self.assertEqual([(r.classification, r.qty) for r in make_damage_settlement(oh.name).items], [("Repairable", 2)])

	def test_serials_are_split_between_good_repairable_and_beyond_repair(self):
		item = self.item({self.kochi: 4}, inspection=1)
		frappe.db.set_value("Item", item, {"has_serial_no": 1, "serial_no_series": "NXGSR-.####"})
		frappe.clear_cache(doctype="Item")
		rc, _s = self.contract([(item, 4)])
		res = self.reserve(rc, default=self.kochi)
		self.deliver(rc, get_dispatch_items(rc, res), res)
		serials = frappe.get_all("Serial No", filters={"item_code": item}, pluck="name", order_by="name")
		if len(serials) < 4:
			self.skipTest("serial numbers are not created by the fixture")
		with self.assertRaises(frappe.ValidationError):
			self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 4, "serial_no": "\n".join(serials),
				"repairable_qty": 1}])
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 4, "serial_no": "\n".join(serials),
			"repairable_qty": 1, "repairable_serial_no": serials[0], "beyond_repair_qty": 1, "beyond_repair_serial_no": serials[1]}])
		s = self.settings
		self.assertEqual((bin_qty(item, s.repair_warehouse), bin_qty(item, s.scrap_warehouse), bin_qty(item, self.kochi)), (1, 1, 2))
		self.assertEqual(frappe.db.get_value("Serial No", serials[0], "warehouse"), s.repair_warehouse)
		self.assertEqual(self.note_state(oh.name).inspection_status, "Completed")

	# ------------------------------------------------------------------ cancel
	def test_cancelling_an_inspected_note_returns_everything_to_site(self):
		item, rc = self.on_site(10)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10, "repairable_qty": 2, "beyond_repair_qty": 1}])
		oh.cancel()
		self.assertEqual(self.note_state(oh.name).docstatus, 2)
		s = self.settings
		self.assertEqual((bin_qty(item, self.kochi), bin_qty(item, s.repair_warehouse), bin_qty(item, s.scrap_warehouse),
			bin_qty(item, s.inspection_warehouse)), (0, 0, 0, 0))
		# the material is back at site and can be returned again
		again = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10}])
		self.assertEqual(again.items[0].at_site_qty, 10)

	def test_a_manual_inspection_must_still_be_cancelled_first(self):
		item, rc = self.on_site(6)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 6}])
		ri = make_inspection(oh.name)
		ri.insert()
		ri.submit()
		with self.assertRaises(frappe.ValidationError):
			frappe.db.savepoint("manual")
			try:
				oh.reload().cancel()
			except Exception:
				frappe.db.rollback(save_point="manual")
				raise
		self.assertEqual(self.note_state(oh.name).docstatus, 1)
		self.assertEqual(len(self.inspections(oh.name)), 1)


# the multi-warehouse tests are inherited for their fixtures only
for _name in [n for n in dir(tmw.TestMultiWarehouse) if n.startswith("test_")]:
	setattr(TestOffHireInspection, _name, None)
