"""第 6 课离线检查；Docker 集成验收单独显式运行。"""

import unittest

import check_session_sandbox
import check_sandbox_tools
import check_sandbox_graph


if __name__ == '__main__':
    suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromModule(module)
                             for module in (check_session_sandbox,check_sandbox_tools,check_sandbox_graph))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
