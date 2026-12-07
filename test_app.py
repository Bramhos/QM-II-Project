import unittest

from streamlit.testing.v1 import AppTest

from analytics import Portfolio, load_orders, seek_goal


ORDERS = (
    b" Order_ID ,Units,Gross_Sales_INR,Net_Sales_INR,Unit_Cost_INR,Delivery_Cost_INR,"
    b"Return_Handling_Cost_INR,Returned,City,Category,Order_Date,Customer_Rating,"
    b"Promised_Delivery_Hours,Actual_Delivery_Hours,Contribution_Profit_INR\n"
    b"one,1,100,80,40,10,0,No,North,Accessories,2026-01-01,4.6,24,22,30\n"
    b"two,2,200,150,30,20,5,Yes,South,Electronics,2026-01-02,,24,30,-85\n"
)


class CalculationTests(unittest.TestCase):
    def setUp(self):
        self.orders, self.notes = load_orders(ORDERS)
        self.portfolio = Portfolio.from_orders(self.orders)

    def test_reconciliation_and_no_change(self):
        actual = self.portfolio.evaluate()
        self.assertEqual(actual, self.portfolio.evaluate((0, 0, 0)))
        self.assertEqual(self.orders["profit"].tolist(), [30, -85])
        self.assertEqual(actual["gross"], 300)
        self.assertEqual(actual["discount"], 70)
        self.assertEqual(actual["refund"], 150)
        self.assertEqual(actual["revenue"], 80)
        self.assertEqual(actual["profit"], -55)
        self.assertEqual(actual["margin"], -55 / 80)
        self.assertEqual(actual["return_rate"], 0.5)

    def test_interacting_interventions(self):
        scenario = self.portfolio.evaluate((0.5, 0.5, 0.5))
        self.assertEqual(scenario["revenue"], 177.5)
        self.assertEqual(scenario["refund"], 87.5)
        self.assertEqual(scenario["return_rate"], 0.25)
        self.assertEqual(scenario["profit"], 60)
        with self.assertRaisesRegex(ValueError, "between"):
            self.portfolio.evaluate((0, 1.01, 0))

    def test_goal_bounds_and_undefined_margin(self):
        for metric, target in (("profit", 30), ("margin", 0.30)):
            changes, ceiling = seek_goal(self.portfolio, metric, target, (0.5, 0.5, 0.5))
            self.assertGreaterEqual(self.portfolio.evaluate(changes)[metric], target)
            self.assertGreaterEqual(ceiling, target)
            self.assertTrue(all(0 <= value <= 0.5 for value in changes))
        changes, ceiling = seek_goal(self.portfolio, "profit", 61, (0.5, 0.5, 0.5))
        self.assertIsNone(changes)
        self.assertEqual(ceiling, 60)
        returned = Portfolio.from_orders(self.orders.loc[self.orders["Returned"]])
        self.assertEqual(seek_goal(returned, "margin", 0.25, (1, 0, 1)), (None, None))
        changes, _ = seek_goal(returned, "margin", 0.25, (1, 1, 1))
        self.assertGreaterEqual(returned.evaluate(changes)["margin"], 0.25)

    def test_validation_and_cleaning(self):
        for csv, message in (
            (b"", "empty"),
            (b"Other\n1\n", "Missing required columns"),
            (ORDERS + b"extra,field\n", "same number of fields"),
            (ORDERS.replace(b",No,", b",maybe,"), "Returned must"),
            (ORDERS.replace(b",80,", b",180,"), "cannot exceed gross"),
            (ORDERS.replace(b"two,2", b"one,2"), "conflicting"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                load_orders(csv)
        cleaned, notes = load_orders(ORDERS + ORDERS.splitlines(keepends=True)[1])
        self.assertEqual(len(cleaned), 2)
        self.assertIn("duplicate", notes[0])


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        self.app = AppTest.from_file("app.py").run()

    def metric(self, label):
        return next(metric.value for metric in self.app.metric if metric.label == label)

    def upload(self, contents=ORDERS, filename="renamed-extract.csv"):
        self.app.file_uploader[0].upload(filename, contents, "text/csv").run()
        self.assertFalse(self.app.exception)

    def test_upload_and_filter(self):
        self.assertIn("Upload a compatible", self.app.info[0].value)
        self.upload()
        self.assertEqual(self.metric("Contribution profit"), "−₹55.00")
        self.assertEqual(self.metric("Delivered on time"), "50.00%")
        self.assertIn("Management Insights", [element.value for element in self.app.subheader])
        self.app.multiselect(key="analysis_City").select("North").run()
        self.assertEqual(self.metric("Contribution profit"), "₹30.00")
        self.app.multiselect(key="analysis_Category").select("Electronics").run()
        self.assertFalse(self.app.exception)
        self.assertIn("No orders match", self.app.warning[0].value)

    def test_scenarios_and_goal_feedback(self):
        self.upload()
        self.assertEqual(self.metric("Hypothetical contribution"), self.metric("Contribution profit"))
        for slider in self.app.slider:
            slider.set_value(50)
        self.app.run()
        self.assertEqual(self.metric("Hypothetical contribution"), "₹60.00")
        self.app.button[0].click().run()
        self.assertIn("Enter a target", self.app.error[0].value)
        self.app.number_input(key="analysis_target").set_value(1000)
        self.app.button[0].click().run()
        self.assertIn("unattainable", self.app.warning[0].value)
        self.app.number_input(key="analysis_target").set_value(-10)
        self.app.button[0].click().run()
        self.assertIn("Feasible plan", self.app.success[0].value)
        self.app.selectbox(key="analysis_goal_metric").select("Contribution margin")
        self.app.number_input(key="analysis_target").set_value(120)
        self.app.button[0].click().run()
        self.assertIn("cannot exceed 100%", self.app.error[0].value)

    def test_invalid_replace_clear_and_independent_sessions(self):
        self.upload(b"Units,Returned\n1,No\n")
        self.assertIn("Missing required columns", self.app.error[0].value)
        self.upload()
        self.app.multiselect(key="analysis_City").select("North").run()
        self.app.slider(key="analysis_change_0").set_value(50).run()
        second = AppTest.from_file("app.py").run()
        self.assertIn("Upload a compatible", second.info[0].value)
        modified = ORDERS.replace(b",80,", b",90,").replace(b",22,30", b",22,40")
        second.file_uploader[0].upload("second-session.csv", modified, "text/csv").run()
        self.assertFalse(second.exception)
        self.assertEqual(next(metric.value for metric in second.metric if metric.label == "Contribution profit"), "−₹45.00")
        self.assertEqual(self.metric("Contribution profit"), "₹30.00")
        self.upload(modified)
        self.assertEqual(self.metric("Contribution profit"), "−₹45.00")
        self.assertEqual(self.app.multiselect(key="analysis_City").value, [])
        self.assertEqual(self.app.slider(key="analysis_change_0").value, 0)
        self.app.file_uploader[0].clear().run()
        self.assertIn("Upload a compatible", self.app.info[0].value)
        self.assertFalse(self.app.metric)
        for key in ("analysis_City", "analysis_change_0"):
            with self.assertRaises(KeyError):
                self.app.session_state[key]


if __name__ == "__main__":
    unittest.main()
