from html.parser import HTMLParser

from fastapi.testclient import TestClient

from ai.report_service.generator import ReportCompiler
from backend.rescue.main import app


class _ReportParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.attributes = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes.extend(attrs)

    def handle_data(self, data):
        self.text.append(data)


def _hostile_report_data():
    return {
        "disaster_type": 'Flood <script>alert("double")</script> & \'single\'',
        "location": '<img src=x onerror="alert(1)"> & coastal',
        "severity": 'High <b>Urgent</b> "quoted" \'single\'',
        "status": "Active <svg onload='alert(2)'>",
        "recommendations": [
            "<script>alert(3)</script>",
            "Normal action & safety checks 🌊",
        ],
        "evidence": "Source <iframe src='javascript:alert(4)'></iframe> & verified",
    }


def _assert_untrusted_values_are_text(html_content, data):
    parser = _ReportParser()
    parser.feed(html_content)
    text = "".join(parser.text)

    assert data["disaster_type"] in text
    assert data["location"] in text
    assert data["severity"] in text
    assert data["status"] in text
    assert all(recommendation in text for recommendation in data["recommendations"])
    assert data["evidence"] in text
    assert {"script", "img", "svg", "iframe"}.isdisjoint(parser.tags)
    assert all(not name.lower().startswith("on") for name, _ in parser.attributes)


def test_html_report_escapes_all_untrusted_fields_but_preserves_report_markup():
    data = _hostile_report_data()
    html_content = ReportCompiler.compile_report(data, format_type="html")

    _assert_untrusted_values_are_text(html_content, data)
    assert "<html>" in html_content
    assert "<style>" in html_content
    assert "<h1>" in html_content
    assert "<ul>" in html_content
    assert "&lt;script&gt;" in html_content
    assert "&quot;" in html_content
    assert "&#x27;" in html_content


def test_markdown_report_keeps_its_existing_structure_and_unicode_text():
    data = {
        "disaster_type": "Flood & landslide 🌧️",
        "location": "Pune",
        "severity": "High",
        "status": "Active",
        "recommendations": ["Coordinate rescue teams"],
        "evidence": "Verified source",
    }

    markdown = ReportCompiler.compile_report(data, format_type="markdown")

    assert markdown.startswith("# 🚨 GEOGUARDIAN AI - SITUATION BRIEFING REPORT")
    assert "Template-generated report" in markdown
    assert "not independently verify incidents" in markdown
    assert "**Event Type**: Flood & landslide 🌧️" in markdown
    assert "- [ ] **Task**: Coordinate rescue teams" in markdown
    assert "> Verified source" in markdown


def test_report_endpoint_returns_escaped_html_with_existing_response_shape():
    data = _hostile_report_data()
    request_data = {key: value for key, value in data.items() if key != "status"}
    with TestClient(app) as client:
        response = client.post(
            "/generate-report",
            json={
                **request_data,
                "format": "html",
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "report_content",
        "format",
        "filename",
        "generation_method",
    }
    assert payload["format"] == "html"
    assert payload["generation_method"] == "static_template"
    assert payload["filename"].startswith("GeoGuardian_Report_")
    assert payload["filename"].endswith(".html")
    endpoint_data = {**data, "status": "Not provided"}
    _assert_untrusted_values_are_text(payload["report_content"], endpoint_data)
    assert "not independently verified" in payload["report_content"]
