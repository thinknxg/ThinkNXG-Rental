"""The customer's LPO (reference and date) on Hire Order, carried to the Rental Contract, its Hire Off-Hire Notes
and its invoices; and the references an Off-Hire Note can be found by.

    bench --site <site> run-tests --module thinknxg_rental.tests.test_hire_references
"""
import frappe
from frappe.utils import add_days, nowdate

from thinknxg_rental.patches.v2_13 import backfill_customer_reference
from thinknxg_rental.tests import test_multi_warehouse as tmw
from thinknxg_rental.thinknxg_rental.doctype.hire_delivery_order.hire_delivery_order import get_dispatch_items
from thinknxg_rental.thinknxg_rental.doctype.hire_order.hire_order import make_contract

LPO, LPO_DATE = "LPO-OM-7781", add_days(nowdate(), -20)


class TestHireReferences(tmw.TestMultiWarehouse):
	def on_site(self, qty):
		item = self.item({self.kochi: qty})
		rc, _site = self.contract([(item, qty)])
		res = self.reserve(rc, default=self.kochi)
		self.deliver(rc, get_dispatch_items(rc, res), res)
		return item, rc

	def test_hire_order_has_the_lpo_fields_and_they_can_be_searched(self):
		meta = frappe.get_meta("Hire Order")
		for name in ("customer_reference", "customer_reference_date"):
			self.assertTrue(meta.has_field(name))
		self.assertEqual(meta.get_field("customer_reference_date").fieldtype, "Date")
		self.assertIn("customer_reference", meta.search_fields)
		self.assertTrue(meta.get_field("customer_reference").in_list_view)
		self.assertTrue(meta.get_field("customer_reference").in_standard_filter)

	def test_one_search_finds_the_open_hire_order_by_any_reference(self):
		from thinknxg_rental.thinknxg_rental.doctype.hire_off_hire_note import hire_off_hire_note as hn
		item, rc = self.on_site(10)
		c = frappe.get_doc("Rental Contract", rc)
		frappe.db.set_value("Rental Contract", rc, "customer_reference", LPO)
		query = lambda fn, txt: [r[0] for r in fn("Hire Order", txt, "name", 0, 20, {"company": self.company})]
		for txt in (LPO, c.customer_name, c.rental_site, c.hire_order, rc):
			self.assertIn(c.hire_order, query(hn.search_hire_orders, txt), txt)
			self.assertIn(rc, [r[0] for r in hn.search_open_contracts("Rental Contract", txt, "name", 0, 20, {"company": self.company})], txt)
		self.assertEqual(hn.get_contract_of_hire_order(c.hire_order), rc)
		# nothing at site any more: no longer offered
		self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 10}])
		self.assertNotIn(c.hire_order, query(hn.search_hire_orders, LPO))
		self.assertNotIn(c.hire_order, query(hn.search_hire_orders, ""))

	def test_delivery_order_takes_the_reference_but_keeps_what_was_typed(self):
		from thinknxg_rental.thinknxg_rental.doctype.hire_delivery_order.hire_delivery_order import get_dispatch_items
		item = self.item({self.kochi: 6})
		rc, _site = self.contract([(item, 6)])
		frappe.db.set_value("Rental Contract", rc, "customer_reference", LPO)
		res = self.reserve(rc, default=self.kochi)
		hdo = self.deliver(rc, get_dispatch_items(rc, res), res)
		name = hdo.name if hasattr(hdo, "name") else hdo
		self.assertEqual(frappe.db.get_value("Hire Delivery Order", name, "customer_reference"), LPO)
		# a later change on the Hire Order / contract never rewrites the submitted delivery
		frappe.db.set_value("Rental Contract", rc, "customer_reference", "CHANGED")
		frappe.get_doc("Hire Delivery Order", name).run_method("before_update_after_submit")
		self.assertEqual(frappe.db.get_value("Hire Delivery Order", name, "customer_reference"), LPO)
		self.assertTrue(frappe.get_meta("Hire Delivery Order").has_field("customer_reference"))
		self.assertIn("customer_reference", frappe.get_meta("Hire Delivery Order").search_fields)

	def test_a_hire_order_of_another_contract_is_refused(self):
		_item, rc = self.on_site(5)
		_item2, other = self.on_site(5)
		doc = frappe.get_doc({"doctype": "Hire Off-Hire Note", "company": self.company, "rental_contract": rc,
			"hire_order": frappe.db.get_value("Rental Contract", other, "hire_order"), "off_hire_date": nowdate(), "return_date": nowdate(),
			"items": [{"item_code": _item, "ownership": "Own", "returned_qty": 1}]})
		with self.assertRaises(frappe.ValidationError):
			doc.insert()

	def test_lpo_reaches_the_contract_and_the_off_hire_note(self):
		item, rc = self.on_site(10)
		ho = frappe.db.get_value("Rental Contract", rc, "hire_order")
		frappe.db.set_value("Hire Order", ho, {"customer_reference": LPO, "customer_reference_date": LPO_DATE})
		mapped = make_contract(ho)
		self.assertEqual((mapped.customer_reference, str(mapped.customer_reference_date)), (LPO, str(LPO_DATE)))
		frappe.db.set_value("Rental Contract", rc, {"customer_reference": LPO, "customer_reference_date": LPO_DATE})
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 4}])
		contract = frappe.get_doc("Rental Contract", rc)
		self.assertEqual((oh.customer_reference, oh.hire_order, oh.hire_order_contract), (LPO, ho, None))
		self.assertEqual((oh.customer, oh.rental_site, oh.project), (contract.customer, contract.rental_site, contract.project))
		found = frappe.get_all("Hire Off-Hire Note", filters={"customer_reference": LPO, "hire_order": ho}, pluck="name")
		self.assertEqual(found, [oh.name])
		# only the contract's own references: a note cannot be pointed at another order by hand
		oh2 = frappe.get_doc("Hire Off-Hire Note", oh.name)
		self.assertEqual(oh2.hire_order, ho)

	def test_the_backfill_fills_only_what_is_empty(self):
		item, rc = self.on_site(6)
		ho = frappe.db.get_value("Rental Contract", rc, "hire_order")
		frappe.db.set_value("Hire Order", ho, {"customer_reference": LPO, "customer_reference_date": LPO_DATE})
		oh = self.off_hire(rc, [{"item_code": item, "ownership": "Own", "returned_qty": 2}])
		frappe.db.set_value("Hire Off-Hire Note", oh.name, {"customer_reference": None, "hire_order": None})
		backfill_customer_reference.execute()
		self.assertEqual(frappe.db.get_value("Rental Contract", rc, "customer_reference"), LPO)
		note = frappe.db.get_value("Hire Off-Hire Note", oh.name, ["customer_reference", "hire_order"], as_dict=True)
		self.assertEqual((note.customer_reference, note.hire_order), (LPO, ho))
		# run again and with a different value on the contract: nothing is overwritten
		frappe.db.set_value("Rental Contract", rc, "customer_reference", "KEEP-ME")
		backfill_customer_reference.execute()
		self.assertEqual(frappe.db.get_value("Rental Contract", rc, "customer_reference"), "KEEP-ME")


for _name in [n for n in dir(tmw.TestMultiWarehouse) if n.startswith("test_")]:
	setattr(TestHireReferences, _name, None)
