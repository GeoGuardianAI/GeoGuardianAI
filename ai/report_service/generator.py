from html import escape
from datetime import datetime, timezone
from typing import Dict, Any

class ReportCompiler:
    @staticmethod
    def compile_report(data: Dict[str, Any], format_type: str = "markdown") -> str:
        """
        Compiles disaster data into structured Markdown or HTML briefing reports.
        """
        disaster_type = data.get("disaster_type", "Not provided")
        location = data.get("location", "Not provided")
        severity = data.get("severity", "Not provided")
        status = data.get("status", "Not provided")
        recommendations = data.get("recommendations", [])
        evidence = data.get("evidence", "No evidence provided.")
        
        # Build list items
        rec_list = ""
        for rec in recommendations:
            rec_list += f"- [ ] **Task**: {rec}\n"
            
        if not rec_list:
            rec_list = "- No recommendations provided.\n"

        markdown_content = f"""# 🚨 GEOGUARDIAN AI - SITUATION BRIEFING REPORT
**Template-generated report** | Generated: {datetime.now(timezone.utc).date().isoformat()}

*Values below are supplied inputs; this template does not independently verify incidents or recommendations.*

---

## 📈 Incident Overview
- **Event Type**: {disaster_type}
- **Location**: {location}
- **Severity Rating**: {severity}
- **Current Status**: {status}

---

## 📋 Provided Action Plan
{rec_list}

---

## 🔍 Evidence Supplied with Report
*Evidence supplied for this report:*
> {evidence}

---

## ⚠️ Generic Template Safety Reminders (Not Incident-Specific)
1. Clear all civilian vehicles within a 5km radius.
2. Confirm secondary satellite links are functional.
3. Responders must remain equipped with flood safety gear.

**Report End**
"""

        if format_type.lower() == "html":
            html_disaster_type = escape(str(disaster_type), quote=True)
            html_location = escape(str(location), quote=True)
            html_severity = escape(str(severity), quote=True)
            html_status = escape(str(status), quote=True)
            html_recommendations = "".join(
                f"<li>{escape(str(rec), quote=True)}</li>"
                for rec in recommendations
            )
            html_evidence = escape(str(evidence), quote=True)
            html_content = f"""
            <html>
            <head>
                <style>
                    body {{ font-family: 'Segoe UI', Arial, sans-serif; background-color: #0d1117; color: #c9d1d9; padding: 25px; }}
                    h1 {{ color: #ff7b72; border-bottom: 2px solid #30363d; padding-bottom: 10px; }}
                    h2 {{ color: #58a6ff; }}
                    ul {{ list-style-type: square; }}
                    .box {{ background: #161b22; border: 1px solid #30363d; border-radius: 6px; padding: 15px; margin: 15px 0; }}
                    .warning {{ border-left: 4px solid #f0883e; background: #261d15; padding: 10px; }}
                </style>
            </head>
            <body>
                <h1>🚨 GeoGuardian AI - Incident Briefing Report</h1>
                <p><em>Template-generated; supplied values are not independently verified.</em></p>
                <div class="box">
                    <h2>Incident Overview</h2>
                    <p><strong>Event Type:</strong> {html_disaster_type}</p>
                    <p><strong>Location:</strong> {html_location}</p>
                    <p><strong>Severity:</strong> {html_severity}</p>
                    <p><strong>Status:</strong> {html_status}</p>
                </div>
                <h2>Recommended Action Plan</h2>
                <ul>
                    {html_recommendations if recommendations else "<li>No recommendations provided.</li>"}
                </ul>
                <div class="box warning">
                    <h2>Supplied Evidence</h2>
                    <p>{html_evidence}</p>
                </div>
            </body>
            </html>
            """
            return html_content
            
        return markdown_content
