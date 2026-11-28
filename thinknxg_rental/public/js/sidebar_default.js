// thinkNXG Rental: the desk sidebar starts collapsed to its icon rail.
//
// The desk already keeps the user's last choice in this browser ("desk-sidebar-collapsed": "1"
// collapsed, "0" expanded), applies it on every page load and saves it when the toggle is clicked.
// What it lacks is a default: with nothing saved it opens expanded. This seeds "collapsed" once,
// only when the user has not chosen yet, so their own toggle choice is never overridden. The
// sidebar, its navigation and the toggle are Frappe's own. Loaded first in app_include_js, before
// the desk builds the sidebar.
(function () {
	const KEY = "desk-sidebar-collapsed";
	try {
		if (window.localStorage.getItem(KEY) === null) window.localStorage.setItem(KEY, "1");
	} catch (e) {
		// storage blocked: the desk then shows its own default
	}
})();
