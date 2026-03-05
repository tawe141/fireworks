import os
import signal
import time
import unittest

from fireworks import Firework, FWorker, LaunchPad
from fireworks.core.rocket_launcher import launch_rocket
from fireworks.core.rocket import SigtermInterrupt
from fireworks.core.tests.tasks import ExceptionTestTask, MalformedAdditionTask, SigtermSelfTask, SleepTask

TESTDB_NAME = "fireworks_unittest"
MODULE_DIR = os.path.dirname(os.path.abspath(__file__))


class RocketTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.lp = None
        cls.fworker = FWorker()
        try:
            cls.lp = LaunchPad(name=TESTDB_NAME, strm_lvl="ERROR")
            cls.lp.reset(password=None, require_password=False)
        except Exception:
            raise unittest.SkipTest("MongoDB is not running in localhost:27017! Skipping tests.")

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.lp:
            cls.lp.connection.drop_database(TESTDB_NAME)

    def setUp(self) -> None:
        pass

    def tearDown(self) -> None:
        self.lp.reset(password=None, require_password=False)
        # Delete launch locations
        if os.path.exists(os.path.join("FW.json")):
            os.remove("FW.json")

    def test_serializable_exception(self) -> None:
        error_test_dict = {"error": "description", "error_code": 1}
        fw = Firework(ExceptionTestTask(exc_details=error_test_dict))
        self.lp.add_wf(fw)
        launch_rocket(self.lp, self.fworker)

        # Check data in the exception
        fw = self.lp.get_fw_by_id(1)
        launches = fw.launches
        assert launches[0].action.stored_data["_exception"]["_details"] == error_test_dict

    def test_postproc_exception(self) -> None:
        fw = Firework(MalformedAdditionTask())
        self.lp.add_wf(fw)
        launch_rocket(self.lp, self.fworker)
        fw = self.lp.get_fw_by_id(1)

        assert fw.state == "FIZZLED"

    def test_timeout_fizzles_job(self) -> None:
        """Job with _timeout=2 and a 10s sleep task should FIZZLE with timeout info."""
        fw = Firework(SleepTask(sleep_secs=10), spec={"_timeout": 2})
        self.lp.add_wf(fw)
        launch_rocket(self.lp, self.fworker)

        fw = self.lp.get_fw_by_id(1)
        assert fw.state == "FIZZLED"
        stored = fw.launches[0].action.stored_data
        assert "_exception" in stored
        details = stored["_exception"]["_details"]
        assert details is not None
        assert details["error"] == "JobTimeoutError"
        assert details["timeout_secs"] == 2

    def test_timeout_allows_fast_job(self) -> None:
        """Job with _timeout=30 and a 0.1s sleep should COMPLETE normally."""
        fw = Firework(SleepTask(sleep_secs=0.1), spec={"_timeout": 30})
        self.lp.add_wf(fw)
        launch_rocket(self.lp, self.fworker)

        fw = self.lp.get_fw_by_id(1)
        assert fw.state == "COMPLETED"

    def test_no_timeout_by_default(self) -> None:
        """Job without _timeout should COMPLETE (backward compatibility)."""
        fw = Firework(SleepTask(sleep_secs=0.1))
        self.lp.add_wf(fw)
        launch_rocket(self.lp, self.fworker)

        fw = self.lp.get_fw_by_id(1)
        assert fw.state == "COMPLETED"

    def test_timeout_between_tasks(self) -> None:
        """5 tasks x 1.5s each with _timeout=3 should FIZZLE via soft between-tasks check."""
        tasks = [SleepTask(sleep_secs=1.5) for _ in range(5)]
        fw = Firework(tasks, spec={"_timeout": 3})
        self.lp.add_wf(fw)
        launch_rocket(self.lp, self.fworker)

        fw = self.lp.get_fw_by_id(1)
        assert fw.state == "FIZZLED"
        details = fw.launches[0].action.stored_data["_exception"]["_details"]
        assert details["error"] == "JobTimeoutError"

    def test_invalid_timeout_fizzles(self) -> None:
        """_timeout=-1 should cause the job to FIZZLE."""
        fw = Firework(SleepTask(sleep_secs=0.1), spec={"_timeout": -1})
        self.lp.add_wf(fw)
        launch_rocket(self.lp, self.fworker)

        fw = self.lp.get_fw_by_id(1)
        assert fw.state == "FIZZLED"

    @unittest.skipUnless(hasattr(signal, "SIGALRM"), "SIGALRM not available (non-Unix)")
    def test_timeout_interrupts_blocked_task(self) -> None:
        """A 60s sleep with _timeout=2 should complete in <10s wall time via SIGALRM."""
        fw = Firework(SleepTask(sleep_secs=60), spec={"_timeout": 2})
        self.lp.add_wf(fw)

        t0 = time.monotonic()
        launch_rocket(self.lp, self.fworker)
        elapsed = time.monotonic() - t0

        fw = self.lp.get_fw_by_id(1)
        assert fw.state == "FIZZLED"
        assert elapsed < 10, f"Job took {elapsed:.1f}s, expected <10s"

    @unittest.skipUnless(hasattr(signal, "SIGTERM"), "SIGTERM not available")
    def test_sigterm_reruns_fw(self) -> None:
        """SIGTERM during task execution should set FW back to READY via rerun_fw."""
        fw = Firework(SigtermSelfTask())
        self.lp.add_wf(fw)

        with self.assertRaises(SigtermInterrupt):
            launch_rocket(self.lp, self.fworker)

        fw = self.lp.get_fw_by_id(1)
        assert fw.state == "READY"
