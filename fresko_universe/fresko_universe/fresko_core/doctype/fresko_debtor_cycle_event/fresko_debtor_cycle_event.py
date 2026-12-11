from frappe.model.document import Document
from fresko_universe.fresko_core.services import cycle_service


class FreskoDebtorCycleEvent(Document):
    def validate(self):
        cycle_service.validate_cycle_event(self)

    def on_trash(self):
        cycle_service.forbid_cycle_change(self)

    def before_rename(self, olddn, newdn, merge=False):
        cycle_service.forbid_cycle_change(self)
