import math
import time
from dataclasses import dataclass, field


# ==============================================================================
# 【区域一：需要你人工填写的工艺与配方参数】
# 每次换卷、换料号或调整接带工艺时在此修改（后续也可接 HMI/配置文件）
# ==============================================================================
@dataclass
class ManualRecipeConfig:
    # 1. 【需填写】卷筒 / 卷芯外径 (Core Diameter)，单位：mm（建议卡尺实测）
    core_dia_mm: float = 183.00

    # 2. 【需填写】放卷材料厚度 (Web Thickness)，单位：mm
    #    注意：若图纸/画面为 μm，请除以 1000（例如 20.0 μm -> 0.020 mm）
    web_thick_mm: float = 0.020

    # 3. 【需填写】初始卷径 / 当前人工标定卷径 (Diameter)，单位：mm
    #    满卷上机填满卷直径；半卷上机或用 SET 校准时填入实测/估算卷径
    init_dia_mm: float = 340.0

    # 4. 【需填写】本卷初始总米数 (Initial Roll Length)，单位：m
    #    若不按总米数扣减剩余米数，可设为 0.0，程序会同时输出“累计已走米数”
    init_length_m: float = 4650.0

    # 5. 【需填写】自动接带切刀保留米数 (Splice Remain Length)，单位：m
    splice_remain_length_m: float = 16.00

    # 6. 【需填写】放卷轴传动减速比 (Gear/Pulley Ratio = 电机/编码器转数 : 放卷轴转数)
    #    若编码器直接装在放卷轴上，填 1.0
    gear_ratio: float = 1.0

    # 7. 【需填写】接带动作响应时间 (Splice Action Time)，单位：s
    #    用于计算提前进入接带准备的 START DIA
    splice_action_time_s: float = 3.0

    # 8. 【需填写】低速盲区阈值 (Min Line Speed)，单位：m/min
    #    低于此线速度时冻结卷径更新，避免低速脉冲抖动和启停干扰
    min_line_speed_mpm: float = 3.0

    # 9. 【需填写】卷径低通滤波系数 (范围 0.005 ~ 0.2)
    #    越小越平滑但响应越慢，越大响应越快但波动略大
    filter_alpha: float = 0.02


# ==============================================================================
# 【区域二：需要你抓取传感器 / 驱动器 / PLC 的实时输入数据结构】
# 在实际产线中，每个控制周期用传感器/PLC 读数填充此结构
# ==============================================================================
@dataclass
class SensorInputs:
    # 【需抓取传感器/编码器】涂布主牵引线速度，单位：m/min
    line_speed_mpm: float = 0.0

    # 【需抓取传感器/伺服/变频器】放卷轴实际转速，单位：rpm
    # 若抓取的是电机转速 motor_rpm，请在抓取值时按 axis_rpm = motor_rpm / gear_ratio 换算
    axis_rpm: float = 0.0

    # 【需抓取 PLC/设备状态信号】设备是否处于运行状态（True=运行，False=停止/待机）
    is_running: bool = False

    # 【需抓取张力/浮动辊状态信号】放卷张力或浮动辊（Dancer）是否建立正常
    tension_ok: bool = True

    # 【可选抓取传感器】浮动辊/张力 PI 直径补偿量，单位：mm（无则保持 0.0）
    pi_dia_correct_mm: float = 0.0

    # 【可选抓取按钮/复位信号】换卷或米数清零触发信号（True 时执行清零/重初始化）
    reset_triggered: bool = False


@dataclass
class UnwinderCalcState:
    current_dia_mm: float
    used_length_m: float = 0.0
    remaining_length_m: float = 0.0
    cut_dia_mm: float = 0.0
    start_dia_mm: float = 0.0
    raw_kinematic_dia_mm: float = 0.0
    status_note: str = "INIT"
    initialized: bool = field(default=False, repr=False)


class UnwinderCalculator:
    def __init__(self, recipe: ManualRecipeConfig):
        self.recipe = recipe
        self.state = UnwinderCalcState(
            current_dia_mm=recipe.init_dia_mm,
            used_length_m=0.0,
            remaining_length_m=recipe.init_length_m,
        )
        self._recalc_splice_thresholds(line_speed_mpm=0.0)
        self.state.initialized = True

    def apply_manual_set(self, new_dia_mm: float | None = None, new_length_m: float | None = None):
        """人工点击 SET 或 RESET 时调用，手动校准卷径或重置米数"""
        if new_dia_mm is not None and new_dia_mm >= self.recipe.core_dia_mm:
            self.state.current_dia_mm = float(new_dia_mm)
        if new_length_m is not None:
            self.state.used_length_m = 0.0
            self.state.remaining_length_m = float(new_length_m)

    def _recalc_splice_thresholds(self, line_speed_mpm: float):
        """根据卷芯直径、材料厚度、接带剩余米数计算 CUT DIA 与 START DIA"""
        d_core = max(self.recipe.core_dia_mm, 0.1)
        thick_mm = max(self.recipe.web_thick_mm, 1e-6)
        remain_mm = max(self.recipe.splice_remain_length_m, 0.0) * 1000.0

        # 切刀触发直径：由卷芯直径 + 接带保留米数对应的圆环面积反算
        cut_dia = math.sqrt(d_core**2 + (4.0 * thick_mm * remain_mm) / math.pi)

        # 接带启动直径：在切刀直径基础上，额外加上接带动作时间内走过的材料长度
        v_mms = max(line_speed_mpm, 0.0) * 1000.0 / 60.0
        prep_mm = v_mms * max(self.recipe.splice_action_time_s, 0.0)
        start_dia = math.sqrt(cut_dia**2 + (4.0 * thick_mm * prep_mm) / math.pi)

        self.state.cut_dia_mm = round(cut_dia, 2)
        self.state.start_dia_mm = round(start_dia, 2)

    def step(self, sensors: SensorInputs, dt_s: float) -> UnwinderCalcState:
        """
        单周期计算函数
        :param sensors: 当前周期抓取的传感器数据
        :param dt_s: 距离上一周期经过的时间（秒），建议 0.01 ~ 0.1s
        """
        dt_s = max(dt_s, 1e-4)
        r = self.recipe
        s = self.state

        if sensors.reset_triggered:
            self.apply_manual_set(new_dia_mm=r.init_dia_mm, new_length_m=r.init_length_m)

        # 更新接带触发直径
        self._recalc_splice_thresholds(sensors.line_speed_mpm)

        # 线速度换算：m/min -> mm/s
        v_line_mms = max(sensors.line_speed_mpm, 0.0) * 1000.0 / 60.0
        delta_l_mm = v_line_mms * dt_s
        delta_l_m = delta_l_mm / 1000.0

        # 判断是否处于有效稳态放卷区间
        valid_motion = (
            sensors.is_running
            and sensors.tension_ok
            and sensors.line_speed_mpm >= r.min_line_speed_mpm
            and sensors.axis_rpm > 0.05
        )

        if not valid_motion:
            # 停机或低速盲区：冻结当前卷径与累计米数，防止除零或低速噪点跳变
            s.status_note = "HOLD (STOPPED OR LOW SPEED)"
            return s

        # 1. 线速度积分累计走带米数与剩余米数
        s.used_length_m += delta_l_m
        if r.init_length_m > 0:
            s.remaining_length_m = max(0.0, r.init_length_m - s.used_length_m)

        # 2. 运动学卷径计算：v = pi * D * (n / 60)  =>  D = (60 * v) / (pi * n)
        #    线速度单位 mm/s，转速单位 rpm，得到直径单位 mm
        d_kinematic = (60.0 * v_line_mms) / (math.pi * sensors.axis_rpm) + sensors.pi_dia_correct_mm
        s.raw_kinematic_dia_mm = round(d_kinematic, 2)

        # 3. 物理合理性限幅（放卷过程卷径单调减小，不允许无故暴增或暴跌）
        d_safe_ref = max(s.current_dia_mm, r.core_dia_mm)
        delta_d_geo_mm = (2.0 * max(r.web_thick_mm, 1e-6) * delta_l_mm) / (math.pi * d_safe_ref)

        if d_kinematic > s.current_dia_mm + 0.5:
            # 异常向上跳变（如打滑瞬间/信号干扰）：抑制为当前直径
            d_filtered_input = s.current_dia_mm
            s.status_note = "CLAMPED_UP (SPIKE FILTERED)"
        elif d_kinematic < s.current_dia_mm - max(delta_d_geo_mm * 10.0, 0.5):
            # 异常向下骤降：按几何递减率限幅
            d_filtered_input = max(r.core_dia_mm, s.current_dia_mm - max(delta_d_geo_mm * 3.0, 0.05))
            s.status_note = "CLAMPED_DOWN (ANOMALY LIMITED)"
        else:
            d_filtered_input = d_kinematic
            s.status_note = "RUNNING_OK"

        # 4. 一阶低通滤波平滑输出卷径
        alpha = min(max(r.filter_alpha, 0.001), 1.0)
        s.current_dia_mm = alpha * d_filtered_input + (1.0 - alpha) * s.current_dia_mm

        # 5. 下限保护：不得小于卷芯外径
        if s.current_dia_mm < r.core_dia_mm:
            s.current_dia_mm = r.core_dia_mm

        return s


# ==============================================================================
# 【区域三：传感器抓取函数示例（部署时替换为你的真实读数代码）】
# ==============================================================================
def read_sensors_from_machine(sim_step: int) -> SensorInputs:
    """
    【需替换为真实传感器/PLC 抓取逻辑】
    例如通过 Modbus TCP / OPC UA / S7 / 串口 / DAQ 读取：
      - 涂布线速度传感器/编码器
      - 放卷轴编码器或伺服/变频器转速反馈
      - 运行状态、张力/摆辊信号、复位按钮
    """
    # --- 下面仅为演示用模拟数据，实际部署请删除模拟段并填入真实读取 ---
    line_speed_mpm = 25.0  # 【抓取】主牵引线速度 (m/min)
    sim_dia_mm = max(183.0, 340.0 - sim_step * 0.25)
    v_mms = line_speed_mpm * 1000.0 / 60.0
    # 模拟放卷轴转速 rpm = (60 * v_mms) / (pi * D)
    axis_rpm = (60.0 * v_mms) / (math.pi * sim_dia_mm)

    return SensorInputs(
        line_speed_mpm=line_speed_mpm,  # 【抓取】线速度 (m/min)
        axis_rpm=axis_rpm,              # 【抓取】放卷轴转速 (rpm)
        is_running=True,                # 【抓取】运行状态
        tension_ok=True,                # 【抓取】张力/摆辊正常状态
        pi_dia_correct_mm=0.0,          # 【抓取】PI 直径修正量 (mm)
        reset_triggered=False,          # 【抓取】清零/复位信号
    )


if __name__ == "__main__":
    # 1. 填入你的工艺参数
    recipe = ManualRecipeConfig(
        core_dia_mm=183.00,           # 【填写】卷芯外径 (mm)
        web_thick_mm=0.020,           # 【填写】材料厚度 (mm)，即 20.0 μm
        init_dia_mm=340.0,            # 【填写】初始卷径 (mm)
        init_length_m=4650.0,         # 【填写】初始卷长 (m)
        splice_remain_length_m=16.00, # 【填写】接带保留米数 (m)
    )

    calc = UnwinderCalculator(recipe)
    dt = 0.05  # 控制周期 50 ms

    # 2. 实际产线中应放在 while True 定时循环中执行（推荐用实际时间差 last_t 算 dt）
    for step in range(1, 21):
        sensors = read_sensors_from_machine(step)
        state = calc.step(sensors, dt_s=dt)

        print(
            f"步数={step:02d} | "
            f"当前卷径={state.current_dia_mm:6.2f} mm | "
            f"已走米数={state.used_length_m:6.2f} m | "
            f"剩余米数={state.remaining_length_m:7.2f} m | "
            f"START_DIA={state.start_dia_mm:6.2f} mm | "
            f"CUT_DIA={state.cut_dia_mm:6.2f} mm | "
            f"状态={state.status_note}"
        )
        time.sleep(0.02)