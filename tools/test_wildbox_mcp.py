"""MCP v2 on a synthetic HTTP transport. No network, account or database required."""
from email.message import Message
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode

from stometric import market, wildbox_mcp as mcp

TEST_TOKEN = "fixture-personal-link-token"
TOOL = {"name": "get_external_analytics", "inputSchema": {
    "properties": {"schema_name": {}, "params": {}, "extra_fields": {"type": "array"}},
    "required": ["schema_name", "params"]}}


def response(body, mime="application/json"):
    out = BytesIO(body)
    out.headers = Message()
    out.headers["Content-Type"] = mime
    return out


class TransportTests(unittest.TestCase):
    def test_link_is_bound_to_provider_and_one_parameter(self):
        url = mcp.ENDPOINT + "?" + urlencode({"wildbox_token": TEST_TOKEN})
        self.assertEqual(mcp.link_token(url + " "), TEST_TOKEN)
        for bad in (url.replace("https:", "http:"), url.replace(".ru/", ".ru.example/"),
                    url.replace("/mcp/v2", "/mcp"), url + "&x=1", url + "#fragment",
                    url + "&" + url.split("?")[1], url.replace("wildbox.ru", "user@wildbox.ru"),
                    url.replace(TEST_TOKEN, "%0d"), url.replace(TEST_TOKEN, "%2z")):
            with self.subTest(), self.assertRaises(mcp.WildboxError) as exc:
                mcp.link_token(bad)
            self.assertNotIn(TEST_TOKEN, str(exc.exception))

    def simulate(self, produce):
        self.requests = []

        def send(req, timeout):
            headers = {k.lower(): v for k, v in req.header_items()}
            msg = json.loads(req.data)
            self.requests.append(msg)
            self.assertEqual(req.full_url, mcp.ENDPOINT + "?" + urlencode({"wildbox_token": TEST_TOKEN}))
            self.assertNotIn("authorization", headers)
            self.assertNotIn("x-wildbox-token", headers)
            if msg["method"] == "initialize":
                result = response(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {
                    "protocolVersion": "2025-06-18"}}).encode())
                result.headers["Mcp-Session-Id"] = "fixture-session"
                return result
            self.assertEqual(headers["mcp-protocol-version"], "2025-06-18")
            self.assertEqual(headers["mcp-session-id"], "fixture-session")
            if msg["method"] == "notifications/initialized":
                self.assertNotIn("id", msg)
                return response(b"")
            result = produce(msg)
            if isinstance(result, BytesIO):
                return result
            return response(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}).encode())

        stub = patch("urllib.request.build_opener", return_value=Mock(open=send))
        stub.start()
        self.addCleanup(stub.stop)
        return mcp.Client(TEST_TOKEN)

    def test_native_product_report_uses_requested_ids_and_dates(self):
        client=object.__new__(mcp.Client)
        item={"name":"external_products_list","annotations":{"readOnlyHint":True},
              "inputSchema":{"properties":{"nm_ids":{"type":"array","items":{"type":"integer"}},
                                           "date_from":{},"date_to":{},"limit":{}},"required":["nm_ids","date_from","date_to"]}}
        args={"params":{"product_ids":"10,20","date_from":"2026-10-26","date_to":"2026-11-24"},
              "schema_name":"external.products.top","max_rows":20}
        with patch.object(client,'tools',return_value=[item]),patch.object(client,'call') as call:
            call.return_value={"data":{"products":[{"nm_id":10,"orders":0,"price":500}]}}
            result=client.product_report(args)
            call.assert_called_once_with("external_products_list",nm_ids=[10,20],date_from="2026-10-26",date_to="2026-11-24",limit=20)
            self.assertEqual(result["rows"][0]["orders"],0)
            call.return_value={"unknown":[]}
            with self.assertRaises(mcp.WildboxError):
                client.product_report(args)

    def test_competitors_and_keywords_use_negotiated_transport_and_contract(self):
        alias = {**TOOL, "name": "read_external_analytics", "annotations": {"readOnlyHint": True}}

        def produce(msg):
            if msg["method"] == "tools/list":
                return {"tools": [alias]} if msg["params"] else {"tools": [], "nextCursor": "second-page"}
            self.assertEqual(msg["params"]["name"], alias["name"])
            args = msg["params"]["arguments"]
            if args["schema_name"] == "external.products.top":
                self.assertEqual(args["extra_fields"], ["orders", "price"])
                return {"structuredContent": {"rows": [{"orders": 9}]}}
            value = {"content": [{"type": "text", "text": json.dumps({"rows": [{"keyword": {"name": "test"}}]})}]}
            data = json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": value})
            return response(('data:\n\nevent: message\ndata: {"jsonrpc":"2.0","method":"notifications/progress"}\n\n'
                             + "data:" + data + "\n\n").encode(), "text/event-stream")

        client = self.simulate(produce)
        self.assertEqual(client.call(TOOL["name"], schema_name="external.products.top", params={},
                                     extra_fields="orders,price")["rows"][0]["orders"], 9)
        self.assertEqual(client.call(TOOL["name"], schema_name="external.products.keywords",
                                     params={})["rows"][0]["keyword"]["name"], "test")
        ids = [msg["id"] for msg in self.requests if "id" in msg]
        self.assertEqual(ids, sorted(set(ids)))

    def test_no_analytics_access_or_unsafe_alias_stops_before_read(self):
        client = self.simulate(lambda m: {"tools": [{**TOOL, "annotations": {"readOnlyHint": False}}]})
        with self.assertRaises(mcp.WildboxError):
            client.call(TOOL["name"], schema_name="external.products.top", params={})
        self.assertNotIn("tools/call", [m["method"] for m in self.requests])

    def test_advertised_parameter_spelling_preserves_filters_dates_and_row_validation(self):
        item = {"name": "get_external_analytics", "inputSchema": {"properties": {
            "schemaName": {}, "queryParams": {}, "extraFields": {"type": "array"}, "maxRows": {}},
            "required": ["queryParams", "schemaName"], "additionalProperties": False}}
        def reply(msg):
            if msg["method"] == "tools/list":
                return {"tools": [item]}
            self.assertEqual(msg["params"]["arguments"], {"schemaName": "external.products.keywords",
                "queryParams": {"period": 7, "product_ids": "123"}, "extraFields": ["orders", "price"], "maxRows": 7})
            return {"structuredContent": {"other": []}}
        client = self.simulate(reply)
        with self.assertRaisesRegex(mcp.WildboxError, "нет таблицы"):
            client.call(TOOL["name"], schema_name="external.products.keywords", params={"period": 7, "product_ids": "123"},
                        extra_fields="orders,price", max_rows=7)

    def test_catalog_diagnostic_distinguishes_cases_without_returning_raw_schema(self):
        alias = {**TOOL, "name": "read_external_analytics", "annotations": {"readOnlyHint": True}}
        incompatible = {"name": TOOL["name"], "inputSchema": {"properties": {
            "scope": {"default": "private fixture"}, "https://example.invalid/private": {}}},
            "description": "private fixture"}
        for reason, items in (("empty", []), ("contract", [incompatible]), ("missing", [{"name": "list_sources"}]),
                              ("ambiguous", [alias, {**alias, "name": "other_external_analytics"}])):
            client = self.simulate(lambda msg: {"tools": items})
            with self.assertRaises(mcp.CatalogMismatch) as error:
                client.analytics_tool()
            diag = error.exception.diagnostic
            self.assertEqual((diag["reason"], diag["total"]), (reason, len(items)))
            self.assertNotIn("private", str(diag))
            if reason == "contract":
                self.assertEqual(diag["tools"], [{"name": TOOL["name"], "fields": ["scope"]}])
            self.assertNotIn("tools/call", [m["method"] for m in self.requests])

    def test_download_discovers_all_196_tools_and_projects_only_technical_metadata(self):
        tools = [{"name": f"fixture_tool_{i}", "description": "private comment"} for i in range(195)]
        tools.append({"name": "fixture_keyword_report", "annotations": {"readOnlyHint": True, "title": "private comment"},
                      "inputSchema": {"properties": {"product_id": {"type": "integer", "default": 918273645},
                                                    "period": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                                                    "https://private.example": {}}, "required": ["product_id"]},
                      "outputSchema": {"properties": {"rows": {"type": "array", "examples": ["private comment"]}}}})
        client = self.simulate(lambda msg: {"tools": tools[50:]} if msg["params"] else
                                           {"tools": tools[:50], "nextCursor": "rest"})
        data = client.catalog_file()
        self.assertEqual((data["total"], data["omitted"], len(data["tools"])), (196, 0, 196))
        last = data["tools"][-1]
        self.assertEqual(last["input"], {"fields": [{"name": "product_id", "types": ["integer"], "required": True},
                                                     {"name": "period", "types": ["integer", "null"], "required": False}],
                                          "omitted": 1})
        self.assertEqual(last["annotations"], {"readOnlyHint": True})
        self.assertEqual(last["output"]["fields"][0]["name"], "rows")
        self.assertNotIn("private", str(data))
        self.assertNotIn("918273645", str(data))
        self.assertNotIn(TEST_TOKEN, str(data))
        self.assertEqual([m["method"] for m in self.requests], ["initialize", "notifications/initialized", "tools/list", "tools/list"])

    def test_structured_error_or_missing_rows_never_becomes_empty_day(self):
        for result in ({"isError": True, "content": [{"text": TEST_TOKEN}]},
                       {"structuredContent": {"unexpected": []}}, {"content": [{"text": "not JSON"}]}):
            client = self.simulate(lambda msg: {"tools": [TOOL]} if msg["method"] == "tools/list" else result)
            with self.assertRaises(mcp.WildboxError) as err:
                client.call(TOOL["name"], schema_name="external.products.top", params={})
            self.assertNotIn(TEST_TOKEN, str(err.exception))

    def test_connection_errors_do_not_disclose_request(self):
        for err in [HTTPError(TEST_TOKEN, 403, TEST_TOKEN, {}, None), URLError(TEST_TOKEN)]:
            with patch("urllib.request.build_opener", return_value=Mock(open=Mock(side_effect=err))):
                result = market.check_token(TEST_TOKEN)
                self.assertTrue(result)
                self.assertNotIn(TEST_TOKEN, result)
        self.assertIsNone(mcp._NoRedirect().redirect_request(None, None, 307, "", {}, "https://example.org/"))

    def test_assistant_inventory_and_native_calls_use_current_catalog(self):
        from stometric import assistant_market as agent
        props = {"properties": {"product_id": {"type": "integer"}}, "required": ["product_id"]}
        read = {"name": "external_search_positions", "annotations": {"readOnlyHint": True}, "inputSchema": props}
        items = [{"name": f"fixture_{i}"} for i in range(48)] + [
            read, {"name": "bloggers_ids", "inputSchema": {"properties": {}}},
            {**read, "name": "external_search_update"},
            {**read, "name": "external_search_history", "inputSchema": {"properties": {"cabinet_id": {}}}},
            {**read, "name": "external_search_stats", "annotations": {"destructiveHint": True, "readOnlyHint": True}},
            {**read, "name": "unknown_scope_stats"},
            {**read, "name": "external_products_list"}, {**read, "name": "external_products_list"}]

        def reply(msg):
            if msg["method"] == "tools/list":
                return {"tools": items[40:]} if msg["params"] else {"tools": items[:40], "nextCursor": "rest"}
            self.assertEqual(msg["params"], {"name": read["name"], "arguments": {"product_id": 10}})
            return {"structuredContent": {"position": 12}}

        client = self.simulate(reply)
        with patch.object(market, "assistant_token", return_value=TEST_TOKEN), patch.object(market, "_Client", return_value=client):
            info = agent.t_help(None, 1, 9, {})
            self.assertEqual((info["advertised"], info["matches"]), (56, 2))
            self.assertEqual(info["access_counts"], {"market_read": 2, "changes": 2, "cabinet_scope": 1, "unverified": 51})
            audit = agent.t_help(None, 1, 9, {"all_methods": True})
            self.assertEqual(audit["next_offset"], 40)
            remaining = agent.t_help(None, 1, 9, {"all_methods": True, "offset": 40})
            self.assertEqual((len(remaining["tools"]), remaining["next_offset"]), (16, None))
            self.assertEqual(agent.t_help(None, 1, 9, {"tool": read["name"]})["tools"][0]["input"]["fields"][0],
                             {"name": "product_id", "types": ["integer"], "required": True})
            self.assertFalse(any(r["method"] == "tools/call" for r in self.requests))
            self.assertEqual(client.call(read["name"], product_id=10), {"position": 12})
            for item in items[50:]:
                with self.assertRaises(mcp.WildboxError):
                    client.call(item["name"], product_id=10)
            for args in ({}, {"product_id": 10, "extra": 1}, {"product_id": {"cabinetId": 8}}):
                with self.assertRaises(mcp.WildboxError):
                    client.call(read["name"], **args)
            self.assertEqual(sum(r["method"] == "tools/call" for r in self.requests), 1)

            from contextlib import nullcontext
            connection = Mock()
            connection.execute.return_value.fetchone.return_value = {"data": {"v": {"position": 3}}}
            with patch.object(agent.db, "connect", side_effect=lambda: nullcontext(connection)):
                args = {"tool": read["name"], "args": {"product_id": 10}}
                self.assertEqual(agent.t_call(None, 1, 9, args), {"result": {"position": 3}, "cached": True})
                read["annotations"]["readOnlyHint"] = False
                self.assertIn("error", agent.t_call(None, 1, 9, args))
                self.assertEqual(sum(r["method"] == "tools/call" for r in self.requests), 1)
