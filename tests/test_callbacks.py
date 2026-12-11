"""交班回电名单 · 跨版本归因、班次归属、晚到补登与性能。"""
import time
import unittest

from domain import forecasts, meter_funnel, touchpoints
from domain.meter_funnel import EARLY_SHIFT, LATE_SHIFT
from tests.support import BusinessCase

ENTRY = 'touch-7'
FORECAST = 'forecast-7'
# 客人看说明的时刻与“满一天后”的查询时刻（全部带时区）。
DAY_ZERO = '2026-12-07T08:00:00+00:00'
AS_OF = '2026-12-08T09:00:00+00:00'
CLICK_AT = '2026-12-07T09:00:00+00:00'
BOOK_AT = '2026-12-07T10:00:00+00:00'


class CallbackRosterTests(BusinessCase):
    kind = 'forecasts'

    def setUp(self):
        super().setUp()
        # 本文件用独立客人编号重建整份名单，先清掉种子演示事件。
        self.conn.execute('DELETE FROM consultation_events')

    def record(self, event, trace, kind, at):
        return meter_funnel.intake(
            self.conn,
            {'event': event, 'touchpoint': ENTRY, 'trace': trace, 'kind': kind, 'at': at},
            'operator',
        )

    def roster(self, as_of=AS_OF):
        return meter_funnel.list_callbacks(
            self.conn,
            {'forecast': FORECAST, 'as_of': as_of, 'window_hours': 24},
            'viewer',
        )

    def republish_entry(self):
        """交班只改值班署名：触点以新版本再发布，电话与机身不变。"""
        return touchpoints.apply(
            self.conn,
            {'ref': ENTRY, 'expected_revision': 1, 'source': 'night-desk',
             'calibration_key': 'cal-7', 'channel': 'web', 'enabled': True,
             'calibrations': 'cal-7'},
            'operator',
        )

    def repoint_forecast(self):
        """预估政策跟随新版本入口，观测口径保持原样。"""
        return forecasts.apply(
            self.conn,
            {**self.payload, 'expected_revision': 1, 'source': 'handover'},
            'operator',
        )

    def build_shop(self, total, booked):
        """total 人点进咨询，其中 booked 人当天约好，其余等待回电。"""
        for index in range(total):
            trace = f'guest-{index:04d}'
            self.record(f'seen-{index}', trace, 'impression', DAY_ZERO)
            self.record(f'click-{index}', trace, 'click', CLICK_AT)
            if index < booked:
                self.record(f'book-{index}', trace, 'reservation', BOOK_AT)

    def test_mature_clicked_and_unbooked_consultations_await_callback(self):
        self.build_shop(total=192, booked=160)
        outcome = self.roster()
        self.assertEqual(outcome['status'], 'ready')
        self.assertEqual(outcome['count'], 32)
        self.assertEqual([item['trace'] for item in outcome['roster']],
                         [f'guest-{index:04d}' for index in range(160, 192)])

    def test_roster_requires_full_day_maturity_after_explanation(self):
        self.build_shop(total=10, booked=0)
        # 距看说明还不满一天：名单为空，但预估仍把这些客人算作未成熟。
        early = self.roster(as_of='2026-12-08T07:59:59+00:00')
        self.assertEqual(early['count'], 0)
        estimate = meter_funnel.estimate(
            self.conn,
            {'forecast': FORECAST, 'as_of': '2026-12-08T07:59:59+00:00', 'window_hours': 24},
            'viewer',
        )
        self.assertEqual(estimate['status'], 'awaiting_maturity')
        self.assertEqual(estimate['pending'], 10)

    def test_guest_who_never_clicked_is_not_called_back(self):
        self.record('seen-lonely', 'lonely', 'impression', DAY_ZERO)
        self.assertEqual(self.roster()['roster'], [])

    def test_booked_guest_never_enters_callback_roster(self):
        self.record('seen-done', 'done', 'impression', DAY_ZERO)
        self.record('click-done', 'done', 'click', CLICK_AT)
        self.record('book-done', 'done', 'reservation', BOOK_AT)
        self.assertEqual(self.roster()['count'], 0)

    def test_each_consultation_number_owns_one_deterministic_shift(self):
        self.build_shop(total=192, booked=160)
        first = self.roster()
        shifts = {item['trace']: item['shift'] for item in first['roster']}
        self.assertEqual(set(shifts.values()), {EARLY_SHIFT, LATE_SHIFT})
        # 连查一百回，号码、人数与班次归属完全一致，两班看到的是同一份名单。
        for _ in range(100):
            again = self.roster()
            self.assertEqual(again['count'], 32)
            self.assertEqual(
                {(item['trace'], item['shift']) for item in again['roster']},
                set(shifts.items()),
            )
        # 同一咨询号无论在哪个流程里计算，归属都对得上。
        for trace, shift in shifts.items():
            self.assertEqual(meter_funnel.assign_shift(trace), shift)

    def test_republishing_entry_signature_keeps_roster_and_owners_intact(self):
        self.build_shop(total=192, booked=160)
        before = self.roster()
        republished = self.republish_entry()
        self.assertEqual(republished['revision'], 2)
        self.repoint_forecast()
        after = self.roster()
        self.assertEqual(after['entry_revision'], 2)
        self.assertEqual(after['count'], 32)
        self.assertEqual(
            [item['trace'] for item in after['roster']],
            [item['trace'] for item in before['roster']],
        )
        self.assertEqual(
            [item['shift'] for item in after['roster']],
            [item['shift'] for item in before['roster']],
        )
        # 新版本之后写入的晚到事件与旧版本事件同属一个入口。
        self.record('seen-new-shift', 'new-shift', 'impression', DAY_ZERO)
        self.record('click-new-shift', 'new-shift', 'click', CLICK_AT)
        grown = self.roster()
        self.assertEqual(grown['count'], 33)
        self.assertIn('new-shift', [item['trace'] for item in grown['roster']])

    def test_funnel_reads_events_across_entry_revisions(self):
        self.build_shop(total=20, booked=12)
        self.republish_entry()
        self.repoint_forecast()
        estimate = meter_funnel.estimate(
            self.conn,
            {'forecast': FORECAST, 'as_of': AS_OF, 'window_hours': 24},
            'viewer',
        )
        self.assertEqual(estimate['status'], 'estimated')
        self.assertEqual((estimate['mature'], estimate['clicks'], estimate['booked']), (20, 20, 12))
        # 预估不再把跨版本的咨询误报成“还在等样本”。
        self.assertNotEqual(estimate['status'], 'awaiting_maturity')

    def test_late_reservation_backfill_removes_one_task_and_is_idempotent(self):
        self.build_shop(total=192, booked=160)
        waiting = 'guest-0160'
        self.assertIn(waiting, [item['trace'] for item in self.roster()['roster']])
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM consultation_events WHERE trace=? AND kind='reservation'", (waiting,)
        ).fetchone()[0], 0)
        late = {'event': 'late-book-160', 'touchpoint': ENTRY, 'trace': waiting,
                'kind': 'reservation', 'at': '2026-12-07T11:00:00+00:00'}
        # 交班后才收到的晚到预约：客人当天约好，回电任务撤掉。
        self.assertEqual(meter_funnel.intake(self.conn, late, 'operator')['status'], 'recorded')
        outcome = self.roster()
        self.assertEqual(outcome['count'], 31)
        self.assertNotIn(waiting, [item['trace'] for item in outcome['roster']])
        estimate = meter_funnel.estimate(
            self.conn,
            {'forecast': FORECAST, 'as_of': AS_OF, 'window_hours': 24},
            'viewer',
        )
        self.assertEqual(estimate['booked'], 161)
        # 补登重试不重复撤单，结果保持稳定。
        self.assertEqual(meter_funnel.intake(self.conn, late, 'operator')['status'], 'duplicate')
        repeated = self.roster()
        self.assertEqual(repeated['count'], 31)
        # 其他客人的班次归属原样保留。
        self.assertEqual(
            {item['trace']: item['shift'] for item in repeated['roster']},
            {item['trace']: item['shift'] for item in outcome['roster']},
        )

    def test_reservation_after_window_does_not_cancel_callback(self):
        self.record('seen-slow', 'slow', 'impression', DAY_ZERO)
        self.record('click-slow', 'slow', 'click', CLICK_AT)
        self.record('book-slow', 'slow', 'reservation', '2026-12-08T08:30:00+00:00')
        outcome = self.roster()
        self.assertEqual([item['trace'] for item in outcome['roster']], ['slow'])

    def test_roster_query_p95_under_four_milliseconds_for_full_entry(self):
        self.build_shop(total=192, booked=160)
        body = {'forecast': FORECAST, 'as_of': AS_OF, 'window_hours': 24}
        for _ in range(20):  # 预热连接与查询计划
            meter_funnel.list_callbacks(self.conn, body, 'viewer')
        timings = []
        for _ in range(100):
            start = time.perf_counter_ns()
            outcome = meter_funnel.list_callbacks(self.conn, body, 'viewer')
            timings.append((time.perf_counter_ns() - start) / 1_000_000)
        self.assertEqual(outcome['count'], 32)
        timings.sort()
        self.assertLess(timings[94], 4.0, f'p95={timings[94]:.3f}ms')


if __name__ == '__main__':
    unittest.main()
