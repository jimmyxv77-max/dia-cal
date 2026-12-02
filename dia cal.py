import math
from dataclasses import dataclass
import streamlit as st

st.set_page_config(
    page_title="Unwinder Diameter & Length Calculator",
    layout="wide",
)


@dataclass
class RecipeParams:
    core_dia_mm: float
    web_thick_mm: float
    init_dia_mm: float
    init_length_m: float
    splice_remain_m: float
    splice_action_s: float
    min_line_speed_mpm: float
    filter_alpha: float


@dataclass
class SensorData:
    line_speed_mpm: float
    axis_rpm: float
    is_running: bool
    tension_ok: bool
    pi_dia_correct_mm: float


def calc_splice_thresholds(p: RecipeParams):
    d_core = max(p.core_dia_mm, 0.1)
    thick = max(p.web_thick_mm, 1e-6)
    remain_mm = max(p.splice_remain_m, 0.0) * 1000.0

    cut_dia = math.sqrt(d_core**2 + (4.0 * thick * remain_mm) / math.pi)
    # 按当前输入线速度估算接带动作期间走带长度
    v_mms = max(0.0, st.session_state.get("last_speed_mpm", 25.0)) * 1000.0 / 60.0
    prep_mm = v_mms * max(p.splice_action_s, 0.0)
    start_dia = math.sqrt(cut_dia**2 + (4.0 * thick * prep_mm) / math.pi)
    return round(cut_dia, 2), round(start_dia, 2)


def step_calculation(p: RecipeParams, s: SensorData, dt_s: float):
    dt_s = max(dt_s, 1e-4)
    d_core = max(p.core_dia_mm, 0.1)
    thick = max(p.web_thick_mm, 1e-6)

    v_mms = max(0.0, s.line_speed_mpm) * 1000.0 / 60.0
    delta_l_mm = v_mms * dt_s
    delta_l_m = delta_l_mm / 1000.0

    valid_motion = (
        s.is_running
        and s.tension_ok
        and s.line_speed_mpm >= p.min_line_speed_mpm
        and s.axis_rpm > 0.05
    )

    if not valid_motion:
        return st.session_state.curr_dia, st.session_state.used_m, st.session_state.rem_m, "HOLD"

    st.session_state.used_m += delta_l_m
    if p.init_length_m > 0:
        st.session_state.rem_m = max(0.0, p.init_length_m - st.session_state.used_m)

    d_kin = (60.0 * v_mms) / (math.pi * s.axis_rpm) + s.pi_dia_correct_mm
    d_ref = max(st.session_state.curr_dia, d_core)
    delta_d_geo = (2.0 * thick * delta_l_mm) / (math.pi * d_ref)

    if d_kin > st.session_state.curr_dia + 0.5:
        d_in = st.session_state.curr_dia
        note = "CLAMP_UP"
    elif d_kin < st.session_state.curr_dia - max(delta_d_geo * 10.0, 0.5):
        d_in = max(d_core, st.session_state.curr_dia - max(delta_d_geo * 3.0, 0.05))
        note = "CLAMP_DOWN"
    else:
        d_in = d_kin
        note = "RUNNING"

    alpha = min(max(p.filter_alpha, 0.001), 1.0)
    new_dia = alpha * d_in + (1.0 - alpha) * st.session_state.curr_dia
    new_dia = max(new_dia, d_core)

    st.session_state.curr_dia = new_dia
    return new_dia, st.session_state.used_m, st.session_state.rem_m, note


st.title("Unwinder Diameter & Remaining Length Calculator")

with st.sidebar:
    st.header("1. Manual Recipe / Material")
    core_dia = st.number_input("Core Diameter (mm)", min_value=1.0, value=183.00, step=1.0)
    web_thick_um = st.number_input("Web Thickness (μm)", min_value=0.1, value=20.0, step=0.5)
    init_dia = st.number_input("Initial Diameter (mm)", min_value=1.0, value=340.0, step=1.0)
    init_len = st.number_input("Initial Roll Length (m)", min_value=0.0, value=4650.0, step=50.0)
    splice_remain = st.number_input("Splice Remain Length (m)", min_value=0.0, value=16.00, step=0.5)
    splice_act_s = st.number_input("Splice Action Time (s)", min_value=0.0, value=3.0, step=0.5)
    min_speed = st.number_input("Min Line Speed Threshold (m/min)", min_value=0.0, value=3.0, step=0.5)
    alpha = st.slider("Filter Alpha", min_value=0.005, max_value=0.20, value=0.02, step=0.005)

    st.header("2. Simulated / Grabbed Sensor Inputs")
    is_running = st.checkbox("Is Running", value=True)
    tension_ok = st.checkbox("Tension / Dancer OK", value=True)
    line_speed = st.number_input("Line Speed (m/min)", min_value=0.0, value=25.0, step=1.0)
    # 默认按当前卷径反推对应转速方便测试，也可手动改
    default_rpm = (60.0 * (line_speed * 1000.0 / 60.0)) / (math.pi * max(st.session_state.get("curr_dia", init_dia), 1.0)) if is_running and line_speed > 0 else 0.0
    axis_rpm = st.number_input("Axis RPM (rpm)", min_value=0.0, value=round(default_rpm, 2), step=0.5)
    pi_corr = st.number_input("PI Diameter Correct (mm)", value=0.0, step=0.1)
    dt_step = st.number_input("Step Time Interval dt (s)", min_value=0.1, max_value=600.0, value=10.0, step=1.0)

if "curr_dia" not in st.session_state:
    st.session_state.curr_dia = float(init_dia)
    st.session_state.used_m = 0.0
    st.session_state.rem_m = float(init_len)
    st.session_state.history = []

st.session_state.last_speed_mpm = line_speed

recipe = RecipeParams(
    core_dia_mm=core_dia,
    web_thick_mm=web_thick_um / 1000.0,
    init_dia_mm=init_dia,
    init_length_m=init_len,
    splice_remain_m=splice_remain,
    splice_action_s=splice_act_s,
    min_line_speed_mpm=min_speed,
    filter_alpha=alpha,
)
sensors = SensorData(
    line_speed_mpm=line_speed,
    axis_rpm=axis_rpm,
    is_running=is_running,
    tension_ok=tension_ok,
    pi_dia_correct_mm=pi_corr,
)

c1, c2, c3, c4 = st.columns(4)
if c1.button("Run 1 Step", type="primary"):
    dia, used, rem, note = step_calculation(recipe, sensors, dt_step)
    st.session_state.history.append({
        "step": len(st.session_state.history) + 1,
        "dia_mm": round(dia, 2),
        "used_m": round(used, 2),
        "rem_m": round(rem, 2),
        "status": note,
    })

if c2.button("Run 20 Steps"):
    for _ in range(20):
        dia, used, rem, note = step_calculation(recipe, sensors, dt_step)
        st.session_state.history.append({
            "step": len(st.session_state.history) + 1,
            "dia_mm": round(dia, 2),
            "used_m": round(used, 2),
            "rem_m": round(rem, 2),
            "status": note,
        })

if c3.button("Reset Roll"):
    st.session_state.curr_dia = float(init_dia)
    st.session_state.used_m = 0.0
    st.session_state.rem_m = float(init_len)
    st.session_state.history = []

cut_dia, start_dia = calc_splice_thresholds(recipe)

m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Current Diameter", f"{st.session_state.curr_dia:.2f} mm")
m2.metric("Used Length", f"{st.session_state.used_m:.2f} m")
m3.metric("Remaining Length", f"{st.session_state.rem_m:.2f} m")
m4.metric("START DIA", f"{start_dia:.2f} mm")
m5.metric("CUT DIA", f"{cut_dia:.2f} mm")

if st.session_state.history:
    st.subheader("Trend & Log")
    st.line_chart(data=st.session_state.history, x="step", y=["dia_mm", "rem_m"])
    st.dataframe(st.session_state.history, use_container_width=True)
else:
    st.info("Adjust parameters in the sidebar and click 'Run 1 Step' or 'Run 20 Steps' to test.")