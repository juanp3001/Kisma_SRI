import unittest
from services.dashboard_connection import connection_state, is_neutralized


class DashboardConnection(unittest.TestCase):
    def state(self, **changes):
        args = dict(neutralized='', installed=True, vat='0000000000000',
                    saved=True, pending=False, last_attempt='updated')
        args.update(changes)
        return connection_state(**args)

    def test_validated_existing_connection(self):
        self.assertEqual(self.state(), 'ready')
        self.assertEqual(self.state(last_attempt='unavailable'), 'ready')

    def test_neutralized_priority(self):
        for value in (True, 'true', '1', 'yes', ' TRUE '):
            self.assertTrue(is_neutralized(value))
            self.assertEqual(self.state(neutralized=value), 'neutralized')

    def test_missing_module_and_ruc(self):
        self.assertEqual(self.state(installed=False), 'missing_dashboard')
        self.assertEqual(self.state(vat=''), 'invalid_ruc')
        self.assertEqual(self.state(vat='１２３４５６７８９０１２３'), 'invalid_ruc')

    def test_cached_or_provider_not_portal_credential(self):
        self.assertEqual(self.state(saved=False), 'missing_credential')

    def test_pending_and_reauthorization(self):
        self.assertEqual(self.state(pending=True), 'pending')
        self.assertEqual(self.state(last_attempt='reauthorize'), 'reauthorize')
