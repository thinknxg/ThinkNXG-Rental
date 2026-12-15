// Full screen child tables.
//
// A "Full Screen" button in the grid toolbar opens the form's own child table in a large dialog.
// The control is MOVED into the dialog (and moved back when it closes), never cloned, so:
//   - there is one table and one data model: frm.doc[fieldname] is what is on screen;
//   - the native Frappe grid keeps all its listeners, validation, calculations and hooks, including
//     the column drag handles (Grid.setup_column_resize);
//   - nothing in the form is restyled while the dialog is open, all styling is scoped to
//     .nxg-expand-dialog (see thinknxg_rental.css).
//
// Add a table by adding it to CONFIG. Opening from code: thinknxg_rental.child_table_expand.open(frm, fieldname).
frappe.provide("thinknxg_rental.child_table_expand");

(function () {
	const CONFIG = {
		"Quotation": ["items"],
		"Sales Invoice": ["items"],
		"Hire Order Contract": ["items", "materials"],
		"Hire Order": ["items"],
		"Job Completion Report": ["job_lines"],
	};
	const NS = ".nxgexpand";
	let seq = 0;

	// A column's drawn width, as the grid would hold it while the user drags it.
	function column_cells(grid) {
		return grid.wrapper.find(".grid-heading-row .grid-static-col[data-fieldname]:not(.grid-data-last)");
	}

	function read_widths(grid) {
		const widths = {};
		column_cells(grid).each(function () {
			const w = Math.round(this.getBoundingClientRect().width);
			if (w > 0) widths[this.getAttribute("data-fieldname")] = w;
		});
		return widths;
	}

	// The same inline width/flex the grid sets while a column is dragged (Grid.setup_column_resize).
	function apply_widths(grid, widths) {
		Object.keys(widths).forEach((fieldname) => {
			const w = widths[fieldname];
			grid.wrapper.find(`.grid-static-col[data-fieldname="${fieldname}"]`).css({ width: `${w}px`, flex: `0 0 ${w}px` });
		});
	}

	function row_count(frm, fieldname) {
		return (frm.doc[fieldname] || []).length;
	}

	function open(frm, fieldname) {
		const control = frm && frm.fields_dict && frm.fields_dict[fieldname];
		const grid = control && control.grid;
		if (!grid || !grid.wrapper || control._nxg_expanded) return;
		const el = control.$wrapper && control.$wrapper.get(0);
		if (!el || !el.parentNode) return;

		const uid = `${NS}${++seq}`; // namespace of this dialog's document listeners
		const label = __(control.df.label || fieldname);
		// Widths as drawn in the form now (a form may fix some in CSS); the dialog starts from the same picture.
		let widths = read_widths(grid);

		const placeholder = document.createComment("nxg-child-table-expand");
		el.parentNode.insertBefore(placeholder, el);

		const dialog = new frappe.ui.Dialog({ title: `${label} - ${frm.doc.name || __("New {0}", [__(frm.doctype)])}`, size: "extra-large" });
		dialog.$wrapper.addClass("nxg-expand-dialog");
		dialog.$body.addClass("nxg-expand-host");
		const $count = $('<span class="nxg-expand-count text-muted"></span>');
		dialog.$wrapper.find(".modal-footer").remove();
		const $footer = $('<div class="nxg-expand-footer small"></div>').appendTo(dialog.$wrapper.find(".modal-content"));
		$footer.append($count).append($(`<span class="text-muted">${__("Drag a column edge to resize. Esc or click outside to close.")}</span>`));
		const update_count = () => $count.text(__("{0} rows", [row_count(frm, fieldname)]));

		// the one table moves into the dialog
		dialog.body.appendChild(el);
		control._nxg_expanded = dialog;
		apply_widths(grid, widths);
		update_count();

		// rows the grid redraws (add, delete, refresh) come back with its own widths: put the current ones back
		let timer = null;
		const observer = new MutationObserver(() => {
			clearTimeout(timer);
			timer = setTimeout(() => {
				if (control._nxg_expanded === dialog) apply_widths(grid, widths);
			}, 30);
		});
		observer.observe(grid.wrapper.get(0), { childList: true, subtree: true });

		// after a drag the header holds the new widths
		$(document).on(`mouseup${uid}`, () => {
			setTimeout(() => {
				if (control._nxg_expanded === dialog) widths = Object.assign(widths, read_widths(grid));
			}, 0);
		});

		const counter = frappe.utils.debounce(update_count, 150);
		dialog.$wrapper.on(`click${NS} change${NS} keyup${NS}`, counter);

		// Escape first closes an open row form (as in the page); the dialog closes on the next one
		const on_key = (e) => {
			if (e.key !== "Escape" && e.keyCode !== 27) return;
			if (dialog.$wrapper.find(".grid-row-open").length) {
				frappe.ui.form.close_grid_form();
				e.preventDefault();
				e.stopImmediatePropagation();
			}
		};
		dialog.$wrapper.get(0).addEventListener("keydown", on_key, true);

		let restored = false;
		function restore() {
			if (restored) return;
			restored = true;
			observer.disconnect();
			clearTimeout(timer);
			$(document).off(uid);
			dialog.$wrapper.off(NS);
			dialog.$wrapper.get(0).removeEventListener("keydown", on_key, true);
			control._nxg_expanded = null;
			// back where it was, in the same state; the grid and its listeners were never touched
			if (placeholder.parentNode) {
				placeholder.parentNode.insertBefore(el, placeholder);
				placeholder.remove();
			}
		}
		// The control must leave the dialog before the modal can be taken apart, or its listeners would go with it.
		dialog.onhide = restore;
		dialog.$wrapper.on(`hidden.bs.modal${NS}`, restore);
		$(document).one(`page-change${uid}`, () => dialog.hide());

		dialog.show();
	}

	function attach(frm) {
		(CONFIG[frm.doctype] || []).forEach((fieldname) => {
			const grid = frm.fields_dict[fieldname] && frm.fields_dict[fieldname].grid;
			if (!grid || !grid.add_custom_button) return;
			// the grid caches buttons by label, so this adds it once
			grid.add_custom_button(__("Full Screen"), () => open(frm, fieldname), "top");
		});
	}

	Object.keys(CONFIG).forEach((doctype) => {
		frappe.ui.form.on(doctype, {
			refresh(frm) {
				attach(frm);
			},
		});
	});

	thinknxg_rental.child_table_expand.open = open;
	thinknxg_rental.child_table_expand.CONFIG = CONFIG;
})();
