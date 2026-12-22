// SnackTrack desk bundle: switches the SnackTrack design system on for SnackTrack screens only.
// The styles live in scss/snacktrack.bundle.scss.
(function () {
	const DOCTYPES = ["Daily Refreshment Log", "Refreshment Order Template", "SnackTrack Settings", "SnackTrack Quick Add Item"];
	function sync() {
		const r = (frappe.get_route && frappe.get_route()) || [];
		const on = (r[0] === "Workspaces" && /^snacktrack$/i.test(r[1] || "")) ||
			((r[0] === "Form" || r[0] === "List" || r[0] === "Report") && DOCTYPES.includes(r[1])) ||
			(r[0] === "query-report" && /refreshment|item-wise|monthly trend|top 10/i.test(r[1] || ""));
		document.body.classList.toggle("snacktrack-ui", !!on);
	}
	$(document).on("page-change", () => { sync(); setTimeout(sync, 300); });
	if (frappe.router && frappe.router.on) frappe.router.on("change", () => setTimeout(sync, 0));
	$(() => { sync(); setTimeout(sync, 800); });
})();
