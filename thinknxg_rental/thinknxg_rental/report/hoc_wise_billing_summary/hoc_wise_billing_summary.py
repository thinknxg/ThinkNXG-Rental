from thinknxg_rental.services import hoc_reports


def execute(filters=None):
	return hoc_reports.run("HOC-wise Billing Summary", filters)
