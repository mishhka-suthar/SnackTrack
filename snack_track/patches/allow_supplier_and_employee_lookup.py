from snack_track.install import ensure_link_permissions


def execute():
	"""Without this, SnackTrack users get an empty Supplier dropdown and cannot pick an Employee."""
	ensure_link_permissions()
