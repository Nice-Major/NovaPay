from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.enum.dml import MSO_THEME_COLOR

OUT = "NovaPay_Case_Study.pptx"
prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)

NAVY = RGBColor(8, 31, 55)
INK = RGBColor(24, 35, 47)
GOLD = RGBColor(218, 177, 63)
PALE = RGBColor(242, 245, 248)
MUTED = RGBColor(100, 113, 126)
WHITE = RGBColor(255, 255, 255)
GREEN = RGBColor(28, 133, 87)
RED = RGBColor(183, 59, 59)
BLUE = RGBColor(42, 104, 160)

TITLE_FONT = "Aptos Display"
BODY_FONT = "Aptos"


def set_bg(slide, color=WHITE):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def rect(slide, x, y, w, h, fill, line=None, radius=False):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE
    s = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    s.fill.solid(); s.fill.fore_color.rgb = fill
    s.line.color.rgb = line or fill
    if radius:
        s.adjustments[0] = 0.08
    return s


def text(slide, value, x, y, w, h, size=18, color=INK, bold=False, font=BODY_FONT, align=None, valign=MSO_ANCHOR.TOP):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame; tf.clear(); tf.word_wrap = True; tf.margin_left = Inches(0.04); tf.margin_right = Inches(0.04)
    tf.vertical_anchor = valign
    p = tf.paragraphs[0]
    p.text = value
    p.font.name = font; p.font.size = Pt(size); p.font.bold = bold; p.font.color.rgb = color
    if align is not None: p.alignment = align
    return box


def rich_lines(slide, lines, x, y, w, h, size=17, color=INK, bullet=True):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame; tf.clear(); tf.word_wrap = True
    tf.margin_left = Inches(0.08); tf.margin_right = Inches(0.04)
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = line
        p.font.name = BODY_FONT; p.font.size = Pt(size); p.font.color.rgb = color
        p.space_after = Pt(8)
        if bullet: p.text = "• " + line
    return box


def header(slide, kicker, title_text, num):
    text(slide, "NOVAPAY PLATFORM  /  ARCHITECTURE CASE STUDY", 0.55, 0.25, 7, 0.25, 10, MUTED, True)
    text(slide, f"{num:02d}", 12.25, 0.22, 0.5, 0.3, 11, GOLD, True, align=PP_ALIGN.RIGHT)
    rect(slide, 0.55, 0.62, 12.2, 0.025, GOLD)
    text(slide, kicker.upper(), 0.6, 0.92, 5, 0.25, 11, GOLD, True)
    text(slide, title_text, 0.6, 1.18, 12, 0.55, 27, NAVY, True, font=TITLE_FONT)


def footer(slide, note="10-minute case study"):
    text(slide, note, 0.6, 7.16, 5, 0.2, 9, MUTED)
    text(slide, "AWS free-tier aware  |  synthetic data only", 8.2, 7.16, 4.5, 0.2, 9, MUTED, align=PP_ALIGN.RIGHT)


def pill(slide, label, x, y, w, color, text_color=WHITE):
    rect(slide, x, y, w, 0.34, color, color, True)
    text(slide, label, x, y+0.02, w, 0.25, 10, text_color, True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)


def add_slide(kicker, title_text, num, bg=WHITE):
    slide = prs.slides.add_slide(prs.slide_layouts[6]); set_bg(slide, bg); header(slide, kicker, title_text, num); footer(slide); return slide

# 1
slide = prs.slides.add_slide(prs.slide_layouts[6]); set_bg(slide, NAVY)
rect(slide, 0, 0, 0.22, 7.5, GOLD)
text(slide, "NOVAPAY", 0.85, 0.65, 3, 0.5, 25, WHITE, True, font=TITLE_FONT)
text(slide, "FINTECH PLATFORM", 0.88, 1.18, 3, 0.25, 11, GOLD, True)
text(slide, "ARCHITECTURE CASE STUDY", 0.88, 2.15, 4.5, 0.3, 14, GOLD, True)
text(slide, "NovaPay Platform\nPipeline & Hardening", 0.85, 2.62, 9.2, 1.45, 36, WHITE, True, font=TITLE_FONT)
text(slide, "A secure, observable, auditable path from laptop to AWS staging", 0.9, 4.35, 8.7, 0.42, 18, RGBColor(214, 222, 232))
text(slide, "Authored by Nice-Major  |  Portfolio Architecture Review", 0.9, 6.65, 7, 0.3, 11, RGBColor(181, 194, 207))
text(slide, "10 MINUTES", 11.15, 6.52, 1.2, 0.45, 13, GOLD, True, align=PP_ALIGN.RIGHT)

# 2
slide = add_slide("01 / the brief", "What makes this task different", 2)
rect(slide, 0.6, 1.95, 5.9, 4.55, PALE, PALE, True)
text(slide, "The product is tiny. The operating context is not.", 0.9, 2.25, 5.1, 0.55, 22, NAVY, True, font=TITLE_FONT)
rich_lines(slide, [
    "Nigerian fintech context: NGN in integer kobo, tiered KYC, NIBSS rails, USSD connectivity.",
    "Regulated-service expectations: auditability, least privilege, incident defensibility.",
    "The API is deliberately trivial; the assessment is about delivery and controls.",
], 0.9, 3.0, 5.1, 2.5, 16)
rect(slide, 6.8, 1.95, 5.9, 4.55, NAVY, NAVY, True)
text(slide, "The non-negotiables", 7.1, 2.25, 4.7, 0.45, 22, GOLD, True, font=TITLE_FONT)
rich_lines(slide, [
    "No plaintext secrets, including history.",
    "No unexplained IAM wildcards.",
    "Container demonstrably non-root.",
    "Critical vulnerability and secret findings fail the build.",
], 7.1, 3.0, 4.9, 2.4, 17, WHITE)
text(slide, "Unique judgement point: show evidence, not adjectives.", 7.1, 5.8, 4.9, 0.35, 13, RGBColor(206, 219, 232), True)

# 3
slide = add_slide("02 / assessment", "Starting point: useful skeleton, incomplete proof", 3)
items = [
    ("Already present", GREEN, "Flask endpoints\nJSON logs + metrics\nSAM + DynamoDB\nThreat model + runbook"),
    ("Hardening applied", BLUE, "Multi-stage image\nRuff lint gate\nIaC Trivy gate\nStaging smoke test"),
    ("Still environment-dependent", GOLD, "AWS OIDC role\nAWS region + account\nSAM deploy permission\nTrivy/Gitleaks local installs"),
]
for i, (label, color, body) in enumerate(items):
    x = 0.7 + i*4.2
    rect(slide, x, 2.0, 3.75, 3.8, PALE if i != 1 else RGBColor(235, 244, 249), PALE, True)
    rect(slide, x, 2.0, 3.75, 0.15, color)
    text(slide, label, x+0.25, 2.35, 3.1, 0.45, 18, NAVY, True, font=TITLE_FONT)
    text(slide, body, x+0.25, 3.05, 3.1, 1.9, 16, INK)
    pill(slide, ["BASELINE", "DELIVERED", "SETUP"][i], x+0.25, 5.1, 1.2, color, NAVY if i == 2 else WHITE)
text(slide, "Decision: use AWS SAM + Lambda + API Gateway + DynamoDB for the demo; avoid introducing ECR/ECS complexity when the rubric rewards controls.", 0.8, 6.25, 11.8, 0.45, 15, NAVY, True)

# 4
slide = add_slide("03 / architecture", "One path, two execution modes", 4)
# boxes
rect(slide, 0.75, 2.05, 2.15, 1.0, RGBColor(239, 244, 249), NAVY, True); text(slide, "Developer\nworkstation", 0.9, 2.27, 1.85, 0.55, 17, NAVY, True, align=PP_ALIGN.CENTER)
rect(slide, 3.55, 2.05, 2.25, 1.0, RGBColor(239, 244, 249), NAVY, True); text(slide, "GitHub Actions\nOIDC", 3.7, 2.27, 1.95, 0.55, 17, NAVY, True, align=PP_ALIGN.CENTER)
rect(slide, 6.55, 1.65, 2.05, 0.9, RGBColor(250, 244, 224), GOLD, True); text(slide, "API Gateway", 6.7, 1.95, 1.75, 0.35, 16, NAVY, True, align=PP_ALIGN.CENTER)
rect(slide, 6.55, 2.8, 2.05, 0.9, RGBColor(250, 244, 224), GOLD, True); text(slide, "Lambda\nwallet API", 6.7, 3.0, 1.75, 0.45, 16, NAVY, True, align=PP_ALIGN.CENTER)
rect(slide, 9.55, 1.65, 2.2, 0.9, RGBColor(239, 248, 242), GREEN, True); text(slide, "DynamoDB\nSSE + PITR", 9.7, 1.88, 1.9, 0.5, 16, NAVY, True, align=PP_ALIGN.CENTER)
rect(slide, 9.55, 2.8, 2.2, 0.9, RGBColor(239, 248, 242), GREEN, True); text(slide, "Secrets Manager", 9.7, 3.08, 1.9, 0.3, 15, NAVY, True, align=PP_ALIGN.CENTER)
# connectors
for x1, y1, x2, y2 in [(2.9,2.55,3.55,2.55),(5.8,2.55,6.55,2.1),(7.58,2.55,7.58,2.8),(8.6,2.1,9.55,2.1),(8.6,3.25,9.55,3.25)]:
    line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)); line.line.color.rgb = MUTED; line.line.width = Pt(2)
text(slide, "LOCAL", 1.25, 3.8, 1.2, 0.3, 12, BLUE, True, align=PP_ALIGN.CENTER)
text(slide, "docker compose  →  Flask  →  synthetic wallet", 0.8, 4.2, 4.2, 0.35, 14, INK, align=PP_ALIGN.CENTER)
text(slide, "AWS STAGING", 7.45, 4.3, 2.0, 0.3, 12, GOLD, True, align=PP_ALIGN.CENTER)
text(slide, "CloudTrail + CloudWatch logs / metrics / alerts are the evidence layer.", 3.0, 5.45, 7.4, 0.35, 16, NAVY, True, align=PP_ALIGN.CENTER)

# 5
slide = add_slide("04 / delivery", "Pipeline: every gate has a purpose and a stop signal", 5)
stages = [("01", "Lint", "ruff + compileall", GREEN), ("02", "Unit test", "6 tests / API contract", GREEN), ("03", "SAST", "Semgrep Python rules", BLUE), ("04", "Dependencies", "Trivy fs: HIGH/CRITICAL", RED), ("05", "Image", "build + Trivy image", RED), ("06", "Secrets", "Gitleaks full history", RED), ("07", "Deploy", "SAM + curl smoke test", GOLD)]
for i, (n, name, detail, color) in enumerate(stages):
    x = 0.65 + i*1.78
    rect(slide, x, 2.1, 1.52, 2.5, PALE, PALE, True)
    pill(slide, n, x+0.18, 2.35, 0.48, color, NAVY if color == GOLD else WHITE)
    text(slide, name, x+0.15, 3.0, 1.22, 0.4, 15, NAVY, True, align=PP_ALIGN.CENTER)
    text(slide, detail, x+0.15, 3.62, 1.22, 0.55, 11, MUTED, align=PP_ALIGN.CENTER)
    if i < len(stages)-1:
        text(slide, "→", x+1.55, 3.1, 0.25, 0.3, 18, GOLD, True, align=PP_ALIGN.CENTER)
rect(slide, 1.1, 5.25, 11.1, 0.85, NAVY, NAVY, True)
text(slide, "Block policy: exit-code 1 on critical findings or detected secrets.\nA report that does not stop promotion is only telemetry, not a control.", 1.4, 5.43, 10.5, 0.48, 16, WHITE, True, align=PP_ALIGN.CENTER)

# 6
slide = add_slide("05 / controls", "The security choices I would defend in the room", 6)
controls = [
    ("Identity", "GitHub OIDC → short-lived AWS role\nTrust scoped to repository + main/environment", BLUE),
    ("Runtime", "Lambda role: DynamoDB GetItem on one table\nSecrets Manager read on one secret\nNo wildcard action/resource", GREEN),
    ("Supply chain", "Pinned action majors, full-history checkout\nSAST, dependency, image, IaC and secret scans", RED),
    ("Container", "Multi-stage build\nNo secrets in image\nUSER app + read-only compose filesystem", GOLD),
]
for i, (label, body, color) in enumerate(controls):
    x = 0.75 + (i%2)*6.1; y = 2.0 + (i//2)*2.15
    rect(slide, x, y, 5.55, 1.65, PALE, PALE, True); rect(slide, x, y, 0.12, 1.65, color)
    text(slide, label, x+0.32, y+0.22, 2.3, 0.35, 18, NAVY, True, font=TITLE_FONT)
    text(slide, body, x+0.32, y+0.72, 4.85, 0.65, 14, INK)
text(slide, "AI judgement recorded: the first generated draft used root and broad permissions; review + tests caught both before adoption.", 0.85, 6.48, 11.6, 0.32, 14, NAVY, True, align=PP_ALIGN.CENTER)

# 7
slide = add_slide("06 / AWS", "AWS free-tier implementation: small, reversible, observable", 7)
left = ["Region: choose one supported region and tag everything.", "SAM deploy creates the CloudFormation stack.", "DynamoDB on-demand + SSE + point-in-time recovery.", "Secrets Manager placeholder generated by CloudFormation.", "CloudWatch logs; CloudTrail for API audit evidence."]
rect(slide, 0.75, 1.95, 6.0, 4.65, PALE, PALE, True)
text(slide, "What is real in AWS", 1.05, 2.25, 4, 0.4, 21, NAVY, True, font=TITLE_FONT)
rich_lines(slide, left, 1.05, 2.9, 5.2, 2.9, 15)
rect(slide, 7.05, 1.95, 5.55, 4.65, RGBColor(250, 244, 224), RGBColor(238, 222, 170), True)
text(slide, "Guardrails for a demo account", 7.35, 2.25, 4.7, 0.4, 21, NAVY, True, font=TITLE_FONT)
rich_lines(slide, ["Use a budget alert before deployment.", "Delete the staging stack after the assessment.", "Do not put real BVN/NIN, customer data or credentials in the demo.", "Secrets Manager is not assumed free: verify current regional pricing."], 7.35, 2.9, 4.65, 2.5, 15)
text(slide, "Cost posture: Lambda/API Gateway/DynamoDB are selected for low idle cost; the account budget is the hard stop.", 7.35, 5.85, 4.7, 0.45, 13, NAVY, True)

# 8
slide = add_slide("07 / hands-on", "What I would show live in five commands", 8)
cmds = [
    ("1", "python -m unittest discover -s tests -v", "prove behavior"),
    ("2", "docker compose up --build", "run local service"),
    ("3", "docker run --rm novapay-wallet:review id", "prove non-root"),
    ("4", "sam validate --template-file template.yaml --lint", "prove IaC shape"),
    ("5", "git push origin main", "let Actions block or deploy"),
]
for i, (n, cmd, why) in enumerate(cmds):
    y = 1.9 + i*0.86
    pill(slide, n, 0.9, y, 0.42, GOLD, NAVY)
    rect(slide, 1.55, y-0.02, 7.9, 0.54, NAVY, NAVY, True)
    text(slide, cmd, 1.78, y+0.08, 7.4, 0.28, 13, WHITE, font="Consolas")
    text(slide, why, 9.8, y+0.08, 2.2, 0.28, 14, MUTED, True)
rect(slide, 0.9, 6.35, 11.5, 0.48, RGBColor(239, 248, 242), RGBColor(175, 220, 192), True)
text(slide, "Local setup to call out: Docker Desktop, Python 3.14, AWS SAM CLI, AWS CLI, Trivy and Gitleaks.", 1.15, 6.47, 11.0, 0.22, 14, GREEN, True, align=PP_ALIGN.CENTER)

# 9
slide = add_slide("08 / operations", "Observability is the bridge from alert to action", 9)
rect(slide, 0.75, 1.95, 3.6, 4.7, PALE, PALE, True)
text(slide, "Signal", 1.05, 2.25, 2.4, 0.4, 21, NAVY, True, font=TITLE_FONT)
rich_lines(slide, ["/health: process alive", "/ready: dependency intent", "/metrics: request/error counters", "JSON logs: request ID, path, status, latency", "CloudTrail: who touched AWS"], 1.05, 2.95, 2.85, 2.7, 15)
rect(slide, 4.85, 1.95, 3.6, 4.7, RGBColor(250,244,224), RGBColor(238,222,170), True)
text(slide, "Alert", 5.15, 2.25, 2.4, 0.4, 21, NAVY, True, font=TITLE_FONT)
text(slide, "Error-rate spike", 5.15, 3.0, 2.5, 0.35, 17, NAVY, True)
text(slide, "Example rule", 5.15, 3.58, 1.6, 0.25, 12, GOLD, True)
text(slide, "rate(novapay_http_errors_total[5m])\n/ rate(novapay_http_requests_total[5m])\n> 0.05 for 5m", 5.15, 3.95, 2.75, 1.0, 14, INK, font="Consolas")
rect(slide, 9.0, 1.95, 3.6, 4.7, RGBColor(239,248,242), RGBColor(175,220,192), True)
text(slide, "Respond", 9.3, 2.25, 2.4, 0.4, 21, NAVY, True, font=TITLE_FONT)
rich_lines(slide, ["Declare incident commander.", "Preserve logs, CloudTrail and SHA.", "Contain role/session access.", "Rotate affected secret.", "Scope GetItem/Scan/Query activity.", "Communicate and close with a control change."], 9.3, 2.95, 2.85, 2.9, 15)

# 10
slide = add_slide("09 / close", "The honest boundary: demo-ready is not bank-ready", 10)
rect(slide, 0.75, 2.0, 5.7, 4.3, RGBColor(239,248,242), RGBColor(175,220,192), True)
text(slide, "Ready to demonstrate", 1.05, 2.35, 4.2, 0.4, 22, GREEN, True, font=TITLE_FONT)
rich_lines(slide, ["Secure delivery workflow with blocking gates.", "Non-root container evidence.", "Least-privilege runtime access.", "AWS staging shape via SAM.", "Local repeatability and runbook."], 1.05, 3.1, 4.6, 2.3, 16)
rect(slide, 6.85, 2.0, 5.7, 4.3, RGBColor(250,244,224), RGBColor(238,222,170), True)
text(slide, "Explicitly deferred", 7.15, 2.35, 4.2, 0.4, 22, GOLD, True, font=TITLE_FONT)
rich_lines(slide, ["Real KYC, NIBSS and remittance integrations.", "Production network isolation and WAF policy.", "Customer authentication and authorization model.", "Data residency and regulatory sign-off.", "DynamoDB data access beyond the synthetic demo."], 7.15, 3.1, 4.6, 2.3, 16)
text(slide, "That boundary is a strength: it prevents a toy service from being presented as a banking platform.", 1.05, 6.55, 11.2, 0.3, 15, NAVY, True, align=PP_ALIGN.CENTER)

# 11
slide = add_slide("appendix", "References and next steps", 11)
text(slide, "Public patterns reviewed", 0.8, 1.9, 4.2, 0.35, 20, NAVY, True, font=TITLE_FONT)
refs = [
    "AWS SAM deployment guide: docs.aws.amazon.com/serverless-application-model/latest/developerguide/using-sam-cli-deploy.html",
    "AWS IAM OIDC guidance: docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_providers_create_oidc.html",
    "aws-actions/configure-aws-credentials: github.com/aws-actions/configure-aws-credentials",
    "aquasecurity/trivy-action: github.com/aquasecurity/trivy-action",
    "gitleaks/gitleaks-action: github.com/gitleaks/gitleaks-action",
]
rich_lines(slide, refs, 0.85, 2.45, 11.2, 2.6, 14)
rect(slide, 0.8, 5.35, 11.7, 0.95, NAVY, NAVY, True)
text(slide, "Next after the interview: provision the OIDC role, set the AWS region, run one protected-main deployment, capture the green Actions run, then delete the demo stack.", 1.1, 5.58, 11.1, 0.42, 15, WHITE, True, align=PP_ALIGN.CENTER)
text(slide, "Questions / discussion", 0.8, 6.6, 4, 0.32, 18, GOLD, True, font=TITLE_FONT)

prs.save(OUT)
print(OUT)
