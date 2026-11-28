from __future__ import annotations

import unittest

from core.reconnect import is_transient_disconnect


class TransientDisconnectTests(unittest.TestCase):
    def test_windows_actively_refused_connection_is_transient(self):
        error = OSError(
            "No connection could be made because the target machine actively refused it"
        )

        self.assertTrue(is_transient_disconnect(error))

    def test_unrelated_configuration_error_is_not_transient(self):
        self.assertFalse(is_transient_disconnect(ValueError("invalid API key")))


if __name__ == "__main__":
    unittest.main()
