from thinknxg_rental.services import hoc_reports


def execute(filters=None):
	return hoc_reports.run("Sales Invoice Traceability Report", filters)
