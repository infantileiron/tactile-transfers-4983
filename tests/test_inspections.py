import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.access import Actor, INSPECTION_ACTOR
from app.errors import BusinessError, Conflict, Forbidden
from tests.support import CatalogCase, EDITOR, PUBLISHER, VIEWER
from app.domain.contracts import POLICY

INSPECTOR = Actor(INSPECTION_ACTOR, "inspection")
DEST = "河门"
GUIDES = ("tactile", "step-free")


class InspectionTests(CatalogCase):
    def observe(self, minute, guide, available, actor=INSPECTOR, destination=DEST):
        return self.catalog.inspect(
            actor,
            {"minute": minute, "destination": destination, "guide": guide, "available": available},
        )

    def fill(self, minute, tactile, step_free, destination=DEST):
        self.observe(minute, "tactile", tactile, destination=destination)
        self.observe(minute, "step-free", step_free, destination=destination)

    def test_nine_oclock_handover_scenario(self):
        self.seed()
        # 九点整前十分钟（530–539）都已查齐，其中两分钟两条线都没路。
        for minute in range(530, 540):
            empty = minute in (532, 537)
            self.fill(minute, not empty, not empty)
        # 九点整（540）触觉线仍没路，无台阶线结果还没出，因此该分钟待查。
        self.observe(540, "tactile", False)

        state = self.catalog.inspection_state(INSPECTOR)
        self.assertEqual(state["checked_periods"], 10)
        self.assertEqual(state["fully_empty_percentage"], 20.0)
        self.assertEqual(state["fully_empty_periods"], 2)
        self.assertEqual(state["pending"], [
            {"minute": 540, "destination": DEST, "missing": ["step-free"]},
        ])

        # 接班员凭截止时刻（最晚九点零分三十秒交到手上）和还欠的答复领单。
        sheet = self.catalog.handover(INSPECTOR, {"deadline": "09:00:30"})
        self.assertTrue(sheet["handover_id"].startswith("HO-"))
        self.assertEqual(sheet["deadline"], "09:00:30")
        self.assertEqual(sheet["checked_periods"], 10)
        self.assertEqual(sheet["fully_empty_percentage"], 20.0)
        self.assertEqual(sheet["pending"], [
            {"minute": 540, "destination": DEST, "missing": ["step-free"]},
        ])

        # 半分钟后无台阶线结果到达：只进入当版最新记录，旧单仍是签发时的数字。
        self.observe(540, "step-free", True)
        later = self.catalog.inspection_state(INSPECTOR)
        self.assertEqual(later["checked_periods"], 11)
        self.assertEqual(later["pending"], [])
        receipt = self.catalog.handover_receipt(INSPECTOR, sheet["handover_id"])
        self.assertEqual(receipt, sheet)
        self.assertEqual(receipt["checked_periods"], 10)
        self.assertEqual(receipt["pending"][0]["missing"], ["step-free"])

    def test_retry_same_minute_does_not_double_count_periods(self):
        self.seed()
        # 同一分钟多问几遍，空查比例仍按分钟算，不会从两成升到六成多。
        empty_minutes = {3, 7, 11, 17}
        for minute in range(0, 20):
            empty = minute in empty_minutes
            self.fill(minute, not empty, not empty)
        for _ in range(5):
            first = self.observe(3, "tactile", False)
            self.assertTrue(first["duplicate"])
        state = self.catalog.inspection_state(INSPECTOR)
        self.assertEqual(state["checked_periods"], 20)
        self.assertEqual(state["fully_empty_periods"], 4)
        self.assertEqual(state["fully_empty_percentage"], 20.0)

    def test_only_inspection_account_observations_count(self):
        self.seed()
        self.fill(0, True, True)
        # 访客（viewer）即使提交同形状的观察，也不算数。
        with self.assertRaises(Forbidden):
            self.observe(1, "tactile", True, actor=VIEWER)
        state = self.catalog.inspection_state(INSPECTOR)
        self.assertEqual(state["checked_periods"], 1)

    def test_invalid_guide_and_non_boolean_available_rejected(self):
        self.seed()
        with self.assertRaisesRegex(BusinessError, "guide"):
            self.catalog.inspect(INSPECTOR, {"minute": 1, "destination": DEST,
                                             "guide": "audio", "available": True})
        with self.assertRaisesRegex(BusinessError, "boolean"):
            self.catalog.inspect(INSPECTOR, {"minute": 1, "destination": DEST,
                                             "guide": "tactile", "available": "no"})

    def test_version_isolation_new_answer_cannot_fill_old_generation_gap(self):
        first = self.seed()
        self.fill(0, True, True)
        self.observe(1, "tactile", False)  # generation 1 下分钟 1 欠无台阶线
        sheet = self.catalog.handover(INSPECTOR, {"deadline": "09:00:30"})
        self.assertEqual(sheet["generation"], first)

        # 巡检与换版并发：发布新版后，同分钟的新答复跟随实际出结果的新版本。
        staged = self.catalog.edit(PUBLISHER, "stage", {"policy": {**POLICY, "marker": "v2"}}, "stage")
        second = self.catalog.edit(
            PUBLISHER, "publish",
            {"revision": staged["revision"], "expected_generation": first}, "publish",
        )["generation"]
        self.assertGreater(second, first)
        answer = self.observe(1, "step-free", True)
        self.assertEqual(answer["generation"], second)
        self.assertFalse(answer["duplicate"])

        # 回看旧版仍能查到当时缺的导引要求，新版同分钟答复补不了旧版缺口。
        old = self.catalog.inspection_state(INSPECTOR, first)
        self.assertEqual(old["checked_periods"], 1)
        self.assertEqual(old["pending"], [{"minute": 1, "destination": DEST, "missing": ["step-free"]}])
        current = self.catalog.inspection_state(INSPECTOR)
        self.assertEqual(current["generation"], second)
        # 旧单保持签发时刻内容不变。
        receipt = self.catalog.handover_receipt(INSPECTOR, sheet["handover_id"])
        self.assertEqual(receipt["pending"], old["pending"])

    def test_concurrent_handover_requests_with_shared_key_issue_one_sheet(self):
        self.seed()
        self.fill(0, True, True)
        workers = 4
        gate = Barrier(workers)
        payload = {"deadline": "09:00:30"}

        def issue(_):
            gate.wait(timeout=5)
            return self.catalog.handover(INSPECTOR, payload, "shared-handover-key")

        with ThreadPoolExecutor(max_workers=workers) as pool:
            sheets = list(pool.map(issue, range(workers)))
        self.assertEqual([sheet["handover_id"] for sheet in sheets], [sheets[0]["handover_id"]] * workers)
        handover_events = [event for event in self.catalog.events(PUBLISHER)
                           if event["action"] == "handover"]
        self.assertEqual(len(handover_events), 1)

    def test_stale_generation_conflicts_during_concurrent_publish(self):
        first = self.seed()
        with self.assertRaises(Conflict):
            self.catalog.inspect(INSPECTOR, {"minute": 9, "destination": DEST,
                                             "guide": "tactile", "available": True,
                                             "generation": first + 99})

    def test_handover_read_latency_under_20ms_p95_with_8000_queries(self):
        self.seed()
        # 两班共留下 8000 条巡检查询（4000 分钟 × 两条线路），单事务批量灌入。
        with self.catalog.store.transaction(write=True) as db:
            db.executemany(
                "INSERT INTO inspection_observations(actor,minute,destination,guide,available,generation) "
                "VALUES (?,?,?,?,?,?)",
                [(INSPECTION_ACTOR, minute, DEST, guide,
                  int(not (minute % 500 == 0)), 1)
                 for minute in range(4000) for guide in GUIDES],
            )
        sheet = self.catalog.handover(INSPECTOR, {"deadline": "09:00:30"})
        handover_id = sheet["handover_id"]
        # 单号直查固定单行，交班单读取延迟以第 95 百分位计不超过 20 毫秒。
        samples = []
        for _ in range(200):
            start = time.perf_counter()
            receipt = self.catalog.handover_receipt(INSPECTOR, handover_id)
            samples.append((time.perf_counter() - start) * 1000.0)
            self.assertEqual(receipt["handover_id"], handover_id)
        ordered = sorted(samples)
        p95 = ordered[int(0.95 * len(ordered)) - 1]
        self.assertLess(p95, 20.0)

    def test_concurrent_identical_observations_share_first_answer(self):
        self.seed()
        workers = 6
        gate = Barrier(workers)

        def observe(_):
            gate.wait(timeout=5)
            return self.observe(8, "tactile", True)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(observe, range(workers)))
        inserted = [result for result in results if not result["duplicate"]]
        self.assertEqual(len(inserted), 1)
        self.assertEqual({result["observation_id"] for result in results}, {inserted[0]["observation_id"]})
        with self.catalog.store.transaction() as db:
            count = db.execute(
                "SELECT COUNT(*) FROM inspection_observations WHERE minute=8 AND guide='tactile'"
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_editor_and_viewer_cannot_inspect_or_handover(self):
        self.seed()
        for actor in (VIEWER, EDITOR, PUBLISHER):
            with self.assertRaises(Forbidden):
                self.catalog.inspect(actor, {"minute": 1, "destination": DEST,
                                             "guide": "tactile", "available": True})
            with self.assertRaises(Forbidden):
                self.catalog.handover(actor, {"deadline": "09:00:30"})
