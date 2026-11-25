import streamlit as st
from pathlib import Path

st.set_page_config(
    page_title="LI-Match AI | Student Portal",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# ---------- Brand styling ----------
GOLD = "#D5A34F"
BLACK = "#171719"
WHITE = "#FFFFFF"
BG = "#F6F6F6"

st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

    html, body, [class*="css"] {
        font-family: 'Inter', sans-serif;
    }
    .stApp { background: #F6F6F6; color: #171719; }
    [data-testid="stHeader"] { background: rgba(0,0,0,0); }
    .block-container { padding-top: 1.5rem; padding-bottom: 3rem; max-width: 1200px; }
    .brand-card {
        background: #FFFFFF; border: 1px solid #EAEAEA; border-radius: 20px;
        padding: 28px; box-shadow: 0 8px 28px rgba(0,0,0,.045);
    }
    .hero {
        background: #171719; color: white; border-radius: 22px; padding: 34px;
        position: relative; overflow: hidden;
    }
    .hero h1 { color: white; font-size: 2.15rem; line-height: 1.2; margin: 0 0 10px 0; }
    .hero p { color: #E5E5E5; margin: 0; font-size: 1rem; }
    .gold { color: #D5A34F; }
    .eyebrow { color: #B7832F; font-weight: 800; letter-spacing: .12em; font-size: .75rem; }
    .section-title { font-size: 1.35rem; font-weight: 800; color: #171719; margin-bottom: .25rem; }
    .muted { color: #777777; font-size: .92rem; }
    div.stButton > button {
        background: #D5A34F; color: #171719; border: 0; border-radius: 10px;
        font-weight: 800; min-height: 44px; padding: 0 22px;
    }
    div.stButton > button:hover { background: #C4913C; color: #171719; border: 0; }
    .stTextInput input, .stSelectbox div[data-baseweb="select"], .stTextArea textarea {
        border-radius: 10px !important;
    }
    .metric-card {
        background: white; border: 1px solid #ECECEC; border-radius: 16px; padding: 18px;
    }
    .metric-label { color: #777; font-size: .85rem; }
    .metric-value { font-size: 1.65rem; font-weight: 800; color: #171719; }
    .tag {
        display: inline-block; padding: 6px 10px; border-radius: 20px;
        background: #F8EEDC; color: #8A5A12; font-size: .78rem; font-weight: 700; margin: 3px;
    }
    #MainMenu, footer { visibility: hidden; }
</style>
""", unsafe_allow_html=True)

logo_file = Path(__file__).parent / "assets" / "li_match_ai_logo.jpeg"

def show_brand():
    left, right = st.columns([1, 5], vertical_alignment="center")
    with left:
        if logo_file.exists():
            st.image(str(logo_file), width=155)
        else:
            st.markdown("## LI-Match <span class='gold'>AI</span>", unsafe_allow_html=True)
    with right:
        st.markdown("<div style='text-align:right;color:#777;font-size:.85rem;'>STUDENT PORTAL</div>", unsafe_allow_html=True)

def login_page():
    show_brand()
    st.write("")
    left, right = st.columns([1.15, 1], gap="large", vertical_alignment="center")

    with left:
        st.markdown("""
        <div class="hero">
            <div class="eyebrow">YOUR INDUSTRIAL TRAINING JOURNEY</div>
            <h1>Find the right place<br>to <span class="gold">grow your future.</span></h1>
            <p>Manage your student profile, organise your experience and prepare your digital portfolio with LI-Match AI.</p>
            <div style="margin-top:28px;color:#D5A34F;font-weight:700;">STUDENT PROFILE &amp; CV INTELLIGENCE</div>
        </div>
        """, unsafe_allow_html=True)
        st.write("")
        st.markdown("<p class='muted'>A smarter way to present your skills, education and potential.</p>", unsafe_allow_html=True)

    with right:
        st.markdown("<div class='brand-card'>", unsafe_allow_html=True)
        st.markdown("<div class='eyebrow'>WELCOME BACK</div><div class='section-title'>Sign in to your account</div><div class='muted'>Enter your details to access your student workspace.</div>", unsafe_allow_html=True)
        st.write("")
        with st.form("login_form"):
            email = st.text_input("Student email", placeholder="name@example.com")
            password = st.text_input("Password", type="password", placeholder="Enter your password")
            remember = st.checkbox("Remember me")
            submitted = st.form_submit_button("Sign In", use_container_width=True)
            if submitted:
                if email and password:
                    st.session_state["demo_logged_in"] = True
                    st.session_state["student_email"] = email
                    st.success("Demo sign-in successful. No account data is being saved.")
                    st.rerun()
                else:
                    st.error("Please enter both your email and password.")
        st.markdown("<div style='text-align:center;color:#888;font-size:.85rem;margin:12px 0;'>New to LI-Match AI?</div>", unsafe_allow_html=True)
        if st.button("Create a student account", use_container_width=True):
            st.session_state["page"] = "register"
            st.rerun()
        st.markdown("</div>", unsafe_allow_html=True)

def register_page():
    show_brand()
    st.write("")
    _, center, _ = st.columns([1, 2, 1])
    with center:
        st.markdown("<div class='brand-card'>", unsafe_allow_html=True)
        st.markdown("<div class='eyebrow'>GET STARTED</div><div class='section-title'>Create your student account</div><div class='muted'>Set up your account to begin building your LI profile.</div>", unsafe_allow_html=True)
        st.write("")
        with st.form("register_form"):
            full_name = st.text_input("Full name", placeholder="Enter your full name")
            student_id = st.text_input("Student ID", placeholder="Enter your student ID")
            email = st.text_input("Student email", placeholder="name@example.com")
            programme = st.text_input("Programme", placeholder="e.g. Bachelor of Computer Science")
            password = st.text_input("Create password", type="password")
            confirm = st.text_input("Confirm password", type="password")
            submitted = st.form_submit_button("Create Account", use_container_width=True)
            if submitted:
                if not all([full_name, student_id, email, password, confirm]):
                    st.error("Please complete all fields.")
                elif password != confirm:
                    st.error("The passwords do not match.")
                else:
                    st.success("Demo registration completed. This information is temporary and is not stored.")
        if st.button("← Back to Login"):
            st.session_state["page"] = "login"
            st.rerun()
        st.markdown("</div>", unsafe_allow_html=True)

def dashboard_page():
    show_brand()
    st.write("")
    st.markdown("""
    <div class="hero">
        <div class="eyebrow">STUDENT WORKSPACE</div>
        <h1>Welcome to <span class="gold">LI-Match AI</span></h1>
        <p>Your student profile and CV intelligence workspace.</p>
    </div>
    """, unsafe_allow_html=True)
    st.write("")
    st.markdown("### Your overview")
    c1, c2, c3 = st.columns(3)
    for col, label, value, detail in [
        (c1, "Profile completion", "25%", "Continue adding your details"),
        (c2, "CV status", "Not uploaded", "Upload your latest CV"),
        (c3, "Portfolio", "Not created", "Build your digital portfolio")
    ]:
        with col:
            st.markdown(f"<div class='metric-card'><div class='metric-label'>{label}</div><div class='metric-value'>{value}</div><div class='muted'>{detail}</div></div>", unsafe_allow_html=True)
    st.write("")
    st.markdown("### Module 1 quick access")
    a, b, c = st.columns(3)
    with a:
        st.markdown("<div class='brand-card'><b>👤 Student Profile</b><p class='muted'>Manage your education, skills and experience.</p></div>", unsafe_allow_html=True)
        st.button("Open Profile", key="profile_btn", use_container_width=True)
    with b:
        st.markdown("<div class='brand-card'><b>📄 CV Upload</b><p class='muted'>Upload a PDF or DOCX resume.</p></div>", unsafe_allow_html=True)
        st.button("Upload CV", key="cv_btn", use_container_width=True)
    with c:
        st.markdown("<div class='brand-card'><b>🌐 Digital Portfolio</b><p class='muted'>Preview your professional student profile.</p></div>", unsafe_allow_html=True)
        st.button("View Portfolio", key="portfolio_btn", use_container_width=True)
    st.caption("Prototype only: buttons and sample figures are UI demonstrations. No database or AI service is connected.")
    if st.button("Sign out"):
        st.session_state["demo_logged_in"] = False
        st.session_state["page"] = "login"
        st.rerun()

if "page" not in st.session_state:
    st.session_state["page"] = "login"

if st.session_state.get("demo_logged_in"):
    dashboard_page()
elif st.session_state["page"] == "register":
    register_page()
else:
    login_page()
#test
