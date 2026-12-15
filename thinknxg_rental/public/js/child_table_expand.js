// Full screen child tables.
//
// A "Full Screen" button in the grid toolbar opens the form's own child table in a large dialog.
// The control is MOVED into the dialog (and moved back when it closes), never cloned, so:
//   - there is one table and one data model: frm.doc[fieldname] is what is on screen;
//   - the native Frappe grid keeps all its listeners, validation, calculations and hooks;
//   - the form's own table is not restyled while the dialog is open.
//
// In the dialog every visible column is fitted into the available width (see distribute), recalculated
// when the dialog opens and whenever the dialog or window changes size. The fitted widths are written as
// rules in a <style> that lives inside the dialog, not onto the grid, so the table in the form keeps
// exactly the layout it had.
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

	// ---- dialog styles: injected by this file, so they never depend on the stylesheet cache; all scoped -------
	const CSS = `
.nxg-expand-dialog .modal-dialog { max-width: 97vw; width: 97vw; margin: 2vh auto; }
.nxg-expand-dialog .modal-content { height: 94vh; display: flex; flex-direction: column; }
.nxg-expand-dialog .modal-body { flex: 1 1 auto; min-height: 0; overflow: hidden; padding: 8px 14px 0; }
.nxg-expand-dialog .modal-body > .nxg-expand-host { height: 100%; }
/* only the table's own control and grid-field are laid out as a column: the fields inside Frappe's row editor are not touched */
.nxg-expand-dialog .nxg-expand-host { position: relative; }
.nxg-expand-dialog .nxg-expand-host > .frappe-control,
.nxg-expand-dialog .nxg-expand-host > .frappe-control > .form-group,
.nxg-expand-dialog .nxg-expand-host > .frappe-control > .form-group > .grid-field,
.nxg-expand-dialog .nxg-expand-host > .frappe-control > .grid-field { height: 100%; display: flex; flex-direction: column; min-height: 0; margin-bottom: 0; }
.nxg-expand-dialog .nxg-expand-host > .frappe-control > .form-group > .clearfix,
.nxg-expand-dialog .nxg-expand-host > .frappe-control > .form-group > .control-label,
.nxg-expand-dialog .nxg-expand-host .grid-field > .control-label,
.nxg-expand-dialog .nxg-expand-hide { display: none !important; }
/* heading fixed on top, rows scroll beneath it (nothing can slide under the heading); sideways scroll moves both */
.nxg-expand-dialog .nxg-expand-host .form-grid-container { flex: 1 1 auto; min-height: 0; overflow-x: auto; overflow-y: hidden; }
.nxg-expand-dialog .nxg-expand-host .form-grid { box-sizing: border-box; overflow: visible; min-width: 100%; width: max-content; height: 100%; display: flex; flex-direction: column; }
.nxg-expand-dialog .nxg-expand-host .grid-heading-row { flex: 0 0 auto; }
.nxg-expand-dialog .nxg-expand-host .grid-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; }
/* Frappe hides every .hidden-xs label inside a modal (".modal .hidden-xs"); buttons added by other apps, e.g. PowerPack's Bulk Selection, keep their text here */
.nxg-expand-dialog .nxg-expand-host .btn .hidden-xs { display: inline !important; }
/* long text wraps instead of being cut off */
.nxg-expand-dialog .nxg-expand-host .data-row.row { height: auto; min-height: 34px; }
.nxg-expand-dialog .nxg-expand-host .grid-static-col { height: auto; min-height: 34px; }
.nxg-expand-dialog .nxg-expand-host .grid-static-col .static-area { white-space: normal; overflow: visible; text-overflow: clip; overflow-wrap: anywhere; line-height: 1.35; height: auto; }
/* Frappe's row editor is position:fixed against the page; inside a dialog that is clipped and its close buttons are lost.
   Here it fills the table area of the dialog instead (heading, its buttons and the fields all visible, body scrolls). */
.nxg-expand-dialog .nxg-expand-host .form-grid-container,
.nxg-expand-dialog .nxg-expand-host .form-grid,
.nxg-expand-dialog .nxg-expand-host .grid-body,
.nxg-expand-dialog .nxg-expand-host .grid-row { position: static !important; }
.nxg-expand-dialog .nxg-expand-host .grid-row.grid-row-open .form-in-grid {
	position: absolute !important; inset: 0 !important; width: auto !important; max-width: none !important; height: 100% !important;
	transform: none !important; margin: 0 !important; box-sizing: border-box; z-index: 20; display: flex; flex-direction: column; overflow: hidden !important;
	background: var(--modal-bg, var(--fg-color, #fff));
}
.nxg-expand-dialog .nxg-expand-host .grid-row.grid-row-open .form-in-grid .grid-form-body { flex: 1 1 auto; min-height: 0; max-height: none !important; overflow: auto; }
.nxg-expand-dialog .nxg-expand-footer { display: flex; justify-content: space-between; align-items: center; gap: 16px; padding: 6px 14px; border-top: 1px solid var(--border-color, #ddd); }
.nxg-expand-dialog .nxg-expand-footer .nxg-expand-note { color: var(--orange-600, #b45309); }
`;
	function ensure_css() {
		if (document.getElementById("nxg-expand-css")) return;
		const el = document.createElement("style");
		el.id = "nxg-expand-css";
		el.textContent = CSS;
		document.head.appendChild(el);
	}

	// ---- width model -----------------------------------------------------------------------------------------
	const NUMERIC = ["Int", "Float", "Currency", "Percent", "Rating"];
	const TEXTY = ["Small Text", "Text", "Long Text", "Text Editor", "Markdown Editor", "HTML Editor", "Code"];
	// [min, base]: min is what a column never goes below; base is what it asks for before content and label.
	const TYPE_WIDTH = {
		Check: [52, 60], Int: [70, 90], Float: [78, 100], Percent: [78, 100], Rating: [90, 110], Currency: [90, 120],
		Date: [100, 115], Time: [90, 100], Datetime: [140, 165], Select: [90, 115], Link: [100, 140],
		"Dynamic Link": [100, 140], Data: [90, 140], Phone: [100, 130], Autocomplete: [100, 140], Duration: [100, 120],
		Attach: [100, 140], "Attach Image": [100, 140], Color: [70, 90], Button: [70, 90],
	};
	// the hard floor: the narrowest a column may be squeezed to before the dialog scrolls sideways instead
	const TYPE_FLOOR = { Check: 44, Int: 58, Float: 62, Percent: 62, Rating: 70, Currency: 70, Date: 84, Time: 70, Datetime: 120, Select: 70, Link: 76, "Dynamic Link": 76, Data: 70, Phone: 84 };
	// fields that deserve the most room, by fieldname
	const WIDE = /(^|_)(item_name|description|item_details|details|remarks|notes?|particulars|specification)$/;
	const MID = /(^|_)(item_code|item|customer|supplier|site|project|jcr|job_type|rental_item)(_|$)/;

	const px_text = (n) => Math.round(n * 7.2);

	function column_model(frm, fieldname, grid, cell_names) {
		const rows = (frm.doc[fieldname] || []).slice(0, 80);
		const cols = [];
		(grid.visible_columns || []).forEach((c) => {
			const df = c && c[0];
			if (!df || !df.fieldname || cell_names.indexOf(df.fieldname) < 0) return;
			const type = df.fieldtype;
			const label = __(df.label || df.fieldname);
			const longest_word = Math.max.apply(null, label.split(/\s+/).map((w) => w.length).concat([3]));
			const texty = TEXTY.indexOf(type) >= 0;
			const wide = WIDE.test(df.fieldname);
			const [tmin, tbase] = TYPE_WIDTH[type] || (texty ? [150, 300] : [90, 130]);
			const text = texty || WIDE.test(df.fieldname);
			let maxlen = 0;
			rows.forEach((r) => {
				const v = r && r[df.fieldname];
				if (v !== undefined && v !== null && v !== "") maxlen = Math.max(maxlen, String(v).length);
			});
			const star = df.reqd ? 12 : 0;
			// a heading may wrap onto two lines, so the minimum is the longest word (or half the label)
			const min = Math.max(tmin, px_text(Math.max(longest_word, Math.ceil(label.length / 2))) + 22 + star);
			let pref = Math.max(tbase, px_text(label.length) + 26 + star);
			pref = Math.max(pref, Math.min(px_text(maxlen) + 22, text ? 520 : Math.round(tbase * 1.35)));
			if (WIDE.test(df.fieldname)) pref = Math.max(pref, 260);
			else if (MID.test(df.fieldname)) pref = Math.max(pref, 150);
			pref = Math.max(pref, min, wide ? 150 : 0);
			// the share of any spare room the column takes, and the most a short column grows to
			const grow = WIDE.test(df.fieldname) ? 5 : text ? 3 : MID.test(df.fieldname) ? 1.6 : 1;
			const cap = text ? Infinity : NUMERIC.indexOf(type) >= 0 || type === "Check" ? Math.round(pref * 1.35) : Math.round(pref * 1.9);
			// headings wrap, so the floor is the longest heading word
			const floor0 = Math.min(min, Math.max(TYPE_FLOOR[type] || (texty ? 96 : 70), px_text(longest_word) + 18 + star));
			const floor = wide ? Math.max(floor0, 110) : floor0;
			cols.push({ fieldname: df.fieldname, floor, min: wide ? Math.max(min, floor, 150) : min, pref, grow, cap });
		});
		return cols;
	}

	// Returns { widths: {fieldname: px}, fits: bool }.
	function distribute(cols, avail) {
		const widths = {};
		if (!cols.length) return { widths, fits: true };
		const sum = (f) => cols.reduce((a, c) => a + f(c), 0);
		const sum_min = sum((c) => c.min);
		const sum_floor = sum((c) => c.floor);
		const sum_pref = sum((c) => c.pref);
		if (sum_floor > avail) {
			// cannot be shown legibly in this width: keep the floors, the dialog scrolls sideways, nothing is hidden
			cols.forEach((c) => (widths[c.fieldname] = c.floor));
			return { widths, fits: false, needed: sum_floor };
		}
		if (sum_min > avail) {
			// tight: between the floor and the comfortable minimum, wrapping carries the long text
			const room = avail - sum_floor;
			const want = sum_min - sum_floor || 1;
			cols.forEach((c) => (widths[c.fieldname] = c.floor + ((c.min - c.floor) * room) / want));
			return finish(cols, widths, avail);
		}
		if (sum_pref >= avail) {
			// between minimum and preferred: each column gives up the same share of what it wanted above its minimum
			const room = avail - sum_min;
			const want = sum_pref - sum_min || 1;
			cols.forEach((c) => (widths[c.fieldname] = c.min + ((c.pref - c.min) * room) / want));
		} else {
			// spare room: start from preferred, hand the rest out by weight, within each column's cap
			cols.forEach((c) => (widths[c.fieldname] = c.pref));
			let left = avail - sum_pref;
			let open = cols.slice();
			for (let pass = 0; pass < 6 && left > 0.5 && open.length; pass++) {
				const total = open.reduce((a, c) => a + c.grow, 0);
				let used = 0;
				open.forEach((c) => {
					const add = Math.min((left * c.grow) / total, c.cap - widths[c.fieldname]);
					widths[c.fieldname] += add;
					used += add;
				});
				left -= used;
				open = open.filter((c) => widths[c.fieldname] < c.cap - 0.5);
			}
			if (left > 0.5) {
				// every capped column is full: the remainder is shared by weight regardless of cap
				const total = sum((c) => c.grow);
				cols.forEach((c) => (widths[c.fieldname] += (left * c.grow) / total));
			}
		}
		return finish(cols, widths, avail);
	}

	// whole pixels; the rounding remainder is spread one pixel at a time
	function finish(cols, widths, avail) {
		let used = 0;
		cols.forEach((c) => (used += widths[c.fieldname] = Math.floor(widths[c.fieldname])));
		let rest = Math.floor(avail) - used;
		for (let i = 0; rest > 0; i = (i + 1) % cols.length, rest--) widths[cols[i].fieldname] += 1;
		return { widths, fits: true };
	}

	function open(frm, fieldname) {
		const control = frm && frm.fields_dict && frm.fields_dict[fieldname];
		const grid = control && control.grid;
		if (!grid || !grid.wrapper || control._nxg_expanded) return;
		const el = control.$wrapper && control.$wrapper.get(0);
		if (!el || !el.parentNode) return;
		ensure_css();

		const uid = `${NS}${++seq}`;
		const label = __(control.df.label || fieldname);
		const placeholder = document.createComment("nxg-child-table-expand");
		el.parentNode.insertBefore(placeholder, el);

		const dialog = new frappe.ui.Dialog({ title: `${label} - ${frm.doc.name || __("New {0}", [__(frm.doctype)])}`, size: "extra-large" });
		dialog.$wrapper.addClass("nxg-expand-dialog");
		dialog.$body.addClass("nxg-expand-host");
		dialog.$wrapper.find(".modal-footer").remove();
		const $footer = $('<div class="nxg-expand-footer small"></div>').appendTo(dialog.$wrapper.find(".modal-content"));
		const $count = $('<span class="nxg-expand-count text-muted"></span>').appendTo($footer);
		const $note = $('<span class="nxg-expand-note"></span>').appendTo($footer);
		const update_count = () => $count.text(__("{0} rows", [(frm.doc[fieldname] || []).length]));

		// the one table moves into the dialog
		dialog.body.appendChild(el);
		control._nxg_expanded = dialog;
		// the dialog does not need its own way in
		control.$wrapper.find(".grid-custom-buttons .btn").filter(function () {
			return $(this).hasClass("nxg-expand-btn");
		}).addClass("nxg-expand-hide");

		// ---- fit all columns --------------------------------------------------------------------------------
		const style = document.createElement("style");
		dialog.$wrapper.get(0).appendChild(style);
		const manual = {}; // columns the user dragged inside this dialog

		function fit() {
			if (control._nxg_expanded !== dialog) return;
			const container = grid.wrapper.find(".form-grid-container").get(0);
			const cells = grid.wrapper.find(".grid-heading-row .grid-static-col").toArray();
			if (!container || !cells.length) return;
			const names = cells.map((c) => c.getAttribute("data-fieldname")).filter(Boolean);
			if (!names.length) return;
			// the checkbox, row number, edit and settings columns keep their width
			let fixed = 0;
			cells.forEach((c) => {
				if (!c.getAttribute("data-fieldname")) fixed += c.getBoundingClientRect().width;
			});
			const body = grid.wrapper.find(".grid-body").get(0);
			const bar = body ? body.offsetWidth - body.clientWidth : 0; // the rows' own vertical scrollbar
			const avail = container.clientWidth - bar - fixed - 4; // 4: the table border
			if (avail < 200) return;
			const cols = column_model(frm, fieldname, grid, names).filter((c) => !(c.fieldname in manual));
			const manual_sum = Object.keys(manual).reduce((a, k) => a + manual[k], 0);
			const result = distribute(cols, avail - manual_sum);
			const widths = Object.assign({}, result.widths, manual);
			let css = "";
			Object.keys(widths).forEach((fn) => {
				const w = Math.round(widths[fn]);
				css += `.nxg-expand-dialog .nxg-expand-host .grid-static-col[data-fieldname="${fn}"]{flex:0 0 ${w}px !important;width:${w}px !important;max-width:${w}px !important;min-width:0 !important}\n`;
			});
			css += ".nxg-expand-dialog .nxg-expand-host .data-row.row{min-width:0 !important}\n";
			style.textContent = css;
			$note.text(
				result.fits
					? ""
					: __("This window is too narrow to show all {0} columns legibly: scroll sideways, no column is hidden.", [names.length])
			);
		}

		// recalculated when the dialog opens, and whenever the dialog or the window changes size
		let timer = null;
		const refit = () => {
			clearTimeout(timer);
			timer = setTimeout(fit, 60);
		};
		let ro = null;
		const container_el = grid.wrapper.find(".form-grid-container").get(0);
		if (window.ResizeObserver && container_el) {
			ro = new ResizeObserver(refit);
			ro.observe(container_el);
		}
		$(window).on(`resize${uid}`, refit);
		// the column set can change while open (settings change, redraw)
		const head_el = grid.wrapper.find(".grid-heading-row").get(0);
		const observer = new MutationObserver(refit);
		if (head_el) observer.observe(head_el, { childList: true, subtree: true });

		// a manual drag: freeze the drawn width inline so the native handler starts from it, drop the fitted
		// rule for that column while it is dragged, and keep what the user chose afterwards
		const on_down = (e) => {
			const handle = e.target.closest && e.target.closest(".grid-col-resize-handle");
			const col = handle && handle.closest(".grid-static-col");
			const fn = col && col.getAttribute("data-fieldname");
			if (!fn) return;
			const w = Math.round(col.getBoundingClientRect().width);
			grid.wrapper.find(`.grid-static-col[data-fieldname="${fn}"]`).css({ width: `${w}px`, flex: `0 0 ${w}px` });
			manual[fn] = w;
			style.textContent = style.textContent
				.split("\n")
				.filter((r) => r && r.indexOf(`[data-fieldname="${fn}"]`) < 0)
				.join("\n");
			$(document).one(`mouseup${uid}`, () => {
				setTimeout(() => {
					const cell = grid.wrapper.find(`.grid-heading-row .grid-static-col[data-fieldname="${fn}"]`).get(0);
					if (cell) manual[fn] = Math.round(cell.getBoundingClientRect().width);
					fit();
				}, 0);
			});
		};
		dialog.$wrapper.get(0).addEventListener("mousedown", on_down, true);

		// after a row editor closes, keep the row it was on clear of the sticky heading
		const row_observer = new MutationObserver((muts) => {
			if (!muts.some((m) => m.oldValue && m.oldValue.indexOf("grid-row-open") >= 0 && !m.target.classList.contains("grid-row-open"))) return;
			setTimeout(() => {
				const box = grid.wrapper.find(".grid-body").get(0);
				const heading = grid.wrapper.find(".grid-heading-row").get(0);
				const row = muts.map((m) => m.target).find((t) => t.classList && t.classList.contains("grid-row"));
				if (!box || !heading || !row) return;
				const over = heading.getBoundingClientRect().bottom - row.getBoundingClientRect().top;
				if (over > 0) box.scrollTop = Math.max(0, box.scrollTop - over - 2);
			}, 60);
		});
		row_observer.observe(grid.wrapper.get(0), { attributes: true, attributeFilter: ["class"], attributeOldValue: true, subtree: true });

		const counter = frappe.utils.debounce(() => {
			update_count();
			refit();
		}, 150);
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
		document.addEventListener("keydown", on_key, true);

		let restored = false;
		function restore() {
			if (restored) return;
			restored = true;
			clearTimeout(timer);
			observer.disconnect();
			row_observer.disconnect();
			if (ro) ro.disconnect();
			$(window).off(`resize${uid}`);
			$(document).off(uid);
			dialog.$wrapper.off(NS);
			document.removeEventListener("keydown", on_key, true);
			dialog.$wrapper.get(0).removeEventListener("mousedown", on_down, true);
			control._nxg_expanded = null;
			// back where it was; the fitted widths live in the dialog's own <style>, so they go with it
			if (placeholder.parentNode) {
				placeholder.parentNode.insertBefore(el, placeholder);
				placeholder.remove();
			}
			control.$wrapper.find(".nxg-expand-hide").removeClass("nxg-expand-hide");
		}
		// The control must leave the dialog before the modal can be taken apart, or its listeners would go with it.
		dialog.onhide = restore;
		dialog.$wrapper.on(`hidden.bs.modal${NS}`, restore);
		$(document).one(`page-change${uid}`, () => dialog.hide());

		dialog.show();
		update_count();
		// the dialog animates in: fit now and again once it has its final size
		fit();
		setTimeout(fit, 250);
		const first_box = grid.wrapper.find(".grid-body").get(0);
		if (first_box) first_box.scrollTop = 0;
	}

	// The button is our own element, not grid.add_custom_button: Frappe caches those by label, and a cached
	// button whose grid was redrawn (saved or submitted documents, refresh_field, reset_grid) is no longer on
	// the page. We check on every refresh, and again whenever the grid's markup changes.
	function ensure_button(frm, fieldname) {
		const control = frm.fields_dict && frm.fields_dict[fieldname];
		const grid = control && control.grid;
		if (!grid || !grid.wrapper || !grid.wrapper.length) return;
		if (control._nxg_expanded) return;
		if (grid.wrapper.find(".nxg-expand-btn").length) return;
		const $btn = $(
			`<button type="button" class="btn btn-xs btn-default btn-custom nxg-expand-btn">${__("Full Screen")}</button>`
		).on("click", () => open(frm, fieldname));
		const $top = grid.wrapper.find(".grid-custom-buttons").first();
		if ($top.length) $top.prepend($btn);
		else grid.wrapper.find(".form-grid-container").first().before($('<div class="grid-custom-buttons"></div>').append($btn));
	}

	function attach(frm) {
		(CONFIG[frm.doctype] || []).forEach((fieldname) => {
			ensure_button(frm, fieldname);
			const control = frm.fields_dict[fieldname];
			if (!control || !control.$wrapper || control._nxg_btn_observer) return;
			let t = null;
			control._nxg_btn_observer = new MutationObserver(() => {
				clearTimeout(t);
				t = setTimeout(() => ensure_button(frm, fieldname), 100);
			});
			control._nxg_btn_observer.observe(control.$wrapper.get(0), { childList: true, subtree: true });
		});
	}

	Object.keys(CONFIG).forEach((doctype) => {
		frappe.ui.form.on(doctype, {
			refresh(frm) {
				attach(frm);
			},
			onload_post_render(frm) {
				attach(frm);
			},
		});
	});

	thinknxg_rental.child_table_expand.open = open;
	thinknxg_rental.child_table_expand.CONFIG = CONFIG;
	thinknxg_rental.child_table_expand._distribute = distribute;
})();
