"""O robô falso não pode deixar rastro no broker.

    cd cloud/scripts && python -m unittest discover -s tests
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import roboFalso  # noqa: E402


class TestRoboFalso(unittest.TestCase):
    def testNadaFicaRetidoNoBroker(self):
        cliente = mock.Mock()
        with (
            mock.patch.object(roboFalso, "conectar", return_value=cliente),
            mock.patch.object(roboFalso.time, "sleep"),
            mock.patch.object(roboFalso.signal, "signal"),
            mock.patch.object(sys, "argv", ["roboFalso.py", "--ciclos", "2"]),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(roboFalso.main(), 0)
        self.assertGreater(cliente.publish.call_count, 0)
        for chamada in cliente.publish.call_args_list:
            self.assertFalse(chamada.kwargs.get("retain", False), chamada)


if __name__ == "__main__":
    unittest.main()
