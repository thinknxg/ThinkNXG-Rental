"""Return inspection recorded on the Hire Off-Hire Note.

Returned material is inspected on the note itself: the result (Repairable, Beyond Repair and the per-row Inspected
tick) is entered there, and the note's own stock entry sends Good stock to the return warehouse, Repairable to the
repair warehouse and Beyond Repair to scrap. There is no separate inspection document, no "all good" tick and no
Inspection Pending status: a row that needs inspection will not submit until it is ticked Inspected.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_off_hire_inspection

It reuses the fixtures of the multi-warehouse tests (own warehouses at three locations); their own tests are not run here.
"""
import frappe
from frappe.utils import flt

from thinknxg_rental.thinknxg_rental.doctype.hire_delivery_order.hire_delivery_order import get_dispatch_items
from thinknxg_rental.thinknxg_rental.doctype.hire_off_hire_note.hire_off_hire_note import make_damage_settlement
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

	def note_state(self, note):
		return frappe.db.get_value("Hire Off-Hire Note", note, ["status", "docstatus"], as_dict=True)

	# ------------------------------------------------------------------ result recorded on the note
	def test_recorded_result_goes_to_good_repair_and_scrap_without_double_counting(self):
		item, rc = self.on_site(20)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 20, "repairable_qty": 3, "beyond_repair_qty": 2}])
		d = oh.items[0]
		self.assertEqual((d.good_qty, d.inspection_completed), (15, 1))
		# Repairable and Beyond Repair are inside Returned
		self.assertEqual((oh.total_returned_qty, oh.off_hire_type), (20, "Full"))
		s = self.settings
		self.assertEqual((bin_qty(item, self.kochi), bin_qty(item, s.repair_warehouse), bin_qty(item, s.scrap_warehouse),
			bin_qty(item, s.inspection_warehouse)), (15, 3, 2, 0))
		self.assertEqual(self.note_state(oh.name).status, "Completed")

	def test_lost_stays_outside_returned(self):
		item, rc = self.on_site(20)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 15, "lost_qty": 5,
			"repairable_qty": 3, "beyond_repair_qty": 2}])
		self.assertEqual((oh.total_returned_qty, oh.total_lost_qty, oh.items[0].good_qty), (15, 5, 10))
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
		self.assertEqual(self.note_state(oh.name).status, "Completed")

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
		# more than what is left at site is refused, whatever the inspection result says
		with self.assertRaises(frappe.ValidationError):
			self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 1}], days_ago=3)

	def test_serials_are_split_between_good_repairable_and_beyond_repair(self):
		"""The serial rule itself (the fixtures do not build serialised stock): named serials must match the quantities."""
		from thinknxg_rental.thinknxg_rental.doctype.hire_off_hire_note.hire_off_hire_note import HireOffHireNote
		note = frappe.new_doc("Hire Off-Hire Note")
		row = frappe._dict(serial_no="S1\nS2\nS3\nS4", repairable_qty=1, beyond_repair_qty=1, repairable_serial_no="S1", beyond_repair_serial_no="S2")
		note.split_serials(row, "")
		self.assertEqual(HireOffHireNote.serials_of(row.serial_no)[2:], ["S3", "S4"])
		for bad in ({"repairable_serial_no": ""}, {"beyond_repair_serial_no": "S1"}, {"repairable_serial_no": "S9"}):
			with self.assertRaises(frappe.ValidationError):
				note.split_serials(frappe._dict(row, **bad), "")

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

	# ------------------------------------------------------------------ every row is inspected on the note
	def test_an_uninspected_row_will_not_submit(self):
		item, rc = self.on_site(12)
		with self.assertRaises(frappe.ValidationError):
			self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 12, "inspection_completed": 0}])
		# ticked Inspected (all good), it goes straight back to the yard it came from; nothing sits under inspection
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 12, "inspection_completed": 1}])
		self.assertEqual(self.note_state(oh.name).status, "Completed")
		self.assertEqual((bin_qty(item, self.kochi), bin_qty(item, self.settings.inspection_warehouse)), (12, 0))

	def test_a_repair_quantity_counts_as_inspected(self):
		item, rc = self.on_site(10)
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10, "repairable_qty": 2, "inspection_completed": 0}])
		self.assertEqual((oh.items[0].inspection_completed, oh.items[0].good_qty), (1, 8))

	def test_the_all_good_tick_and_deferred_inspection_no_longer_exist(self):
		note = frappe.get_meta("Hire Off-Hire Note")
		for fieldname in ("all_returned_good", "inspection_status"):
			self.assertFalse(note.has_field(fieldname), fieldname)
		self.assertFalse(frappe.get_meta("Hire Off-Hire Item").has_field("inspected_in_note"))
		self.assertNotIn("Inspection Pending", note.get_field("status").options.split("\n"))
		self.assertFalse(frappe.db.exists("DocType", "Rental Return Inspection"))


# the multi-warehouse tests are inherited for their fixtures only
for _name in [n for n in dir(tmw.TestMultiWarehouse) if n.startswith("test_")]:
	setattr(TestOffHireInspection, _name, None)
