import streamlit as st
import random
import time
import json
import os

# ==========================================
# 1. 后端核心引擎
# ==========================================
class Card:
    def __init__(self, name, level=0):
        self.name = name
        self.level = level
        self.soul = 0 
        self.effects = []

class Effect:
    def __init__(self, trigger, action_func, name=""):
        self.trigger = trigger
        self.action_func = action_func
        self.name = name 
        self.used = False 

class GameEngine:
    def __init__(self, opp_deck_size, opp_cx, opp_level, opp_clock, p_deck_size, p_trigger):
        self.opp_level = opp_level
        self.opp_clock = opp_clock
        
        self.opp_deck = [{"is_cx": True, "level": 0} for _ in range(opp_cx)] + \
                        [{"is_cx": False, "level": random.randint(0, 3)} for _ in range(opp_deck_size - opp_cx)]
        random.shuffle(self.opp_deck)
        self.opp_waiting_room = []

        # 玩家卡组进化：包含完整的魂标和等级属性
        self.player_waiting_room = []
        self.player_deck = []
        self.p_deck_init = p_deck_size
        self.p_trigger_init = p_trigger
        p_cx_count = min(8, p_deck_size)
        
        for i in range(p_deck_size):
            is_cx = i < p_cx_count
            has_trigger = i < p_trigger
            level = 0 if is_cx else random.randint(0, 3)
            self.player_deck.append({"is_cx": is_cx, "has_trigger": has_trigger, "level": level})
        random.shuffle(self.player_deck)
        
        self.front_row = []
        self.back_row = []

    @property
    def all_characters(self):
        return self.front_row + self.back_row

    def refresh_opp(self):
        self.opp_deck = self.opp_waiting_room.copy()
        random.shuffle(self.opp_deck)
        self.opp_waiting_room = []
        if self.opp_deck:
            self.take_damage(1)

    def take_damage(self, amount):
        """凭空加血 (如打倒进血)"""
        self.opp_clock += amount
        while self.opp_clock >= 7:
            self.opp_level += 1
            self.opp_clock -= 7

    def clock_opp_top(self, amount):
        """将对手顶端卡直接塞进时计区 (不可取消的逃课进钟)"""
        for _ in range(amount):
            if not self.opp_deck: self.refresh_opp()
            if not self.opp_deck: break
            self.opp_deck.pop(0) # 卡片直接消失在时计区
            self.take_damage(1)

    def deal_damage(self, amount, force_clock_level=None, source_card=None):
        if amount <= 0: return True
        resolution_zone = []
        is_cancelled = False
        
        for _ in range(amount):
            if not self.opp_deck: self.refresh_opp()
            if not self.opp_deck: break
            card = self.opp_deck.pop(0)
            resolution_zone.append(card)
            
            if not self.opp_deck: self.refresh_opp()
            if card["is_cx"]:
                is_cancelled = True
                break
                
        if is_cancelled:
            if force_clock_level is not None: # 路人女主机制
                for c in resolution_zone:
                    if c["level"] >= force_clock_level:
                        self.take_damage(1)
                    else:
                        self.opp_waiting_room.append(c)
            else:
                self.opp_waiting_room.extend(resolution_zone)
                
            # 核心机制：伤害取消时，触发来源卡的 OnDamageCancel 效果
            if source_card:
                self.trigger_effects("OnDamageCancel", source_card, cancelled_damage=amount)
            return False
        else:
            self.take_damage(len(resolution_zone))
            self.opp_waiting_room.extend(resolution_zone)
            return True

    def reveal_opp_top(self):
        if not self.opp_deck: self.refresh_opp()
        if not self.opp_deck: return None
        card = self.opp_deck.pop(0)
        self.opp_waiting_room.append(card)
        return card

    def mill_opp_bottom(self, count):
        milled_cards = []
        for _ in range(count):
            if not self.opp_deck: self.refresh_opp()
            if not self.opp_deck: break 
            card = self.opp_deck.pop(-1)
            self.opp_waiting_room.append(card)
            milled_cards.append(card)
        return milled_cards

    def pop_player_top(self):
        """抽取玩家牌库顶1张卡，带自动洗牌"""
        if not self.player_deck:
            self.player_deck = self.player_waiting_room.copy()
            random.shuffle(self.player_deck)
            self.player_waiting_room = []
        if not self.player_deck: return None
        return self.player_deck.pop(0)

    def anti_compress_opp(self, max_count):
        non_cxs = [c for c in self.opp_waiting_room if not c["is_cx"]]
        cards_to_return = non_cxs[:max_count]
        for c in cards_to_return:
            self.opp_waiting_room.remove(c)
            self.opp_deck.append(c)
        if cards_to_return:
            random.shuffle(self.opp_deck)

    def trigger_step(self):
        card = self.pop_player_top()
        if not card: return 0
        self.player_waiting_room.append(card)
        return 1 if card["has_trigger"] else 0

    def trigger_effects(self, timing, source_card, **kwargs):
        for effect in source_card.effects:
            if effect.trigger == timing and not effect.used:
                effect.used = True
                effect.action_func(self, source_card, **kwargs)

    def run_climax_phase(self):
        for card in self.all_characters:
            self.trigger_effects("StartClimaxPhase", card)

    def simulate_attack(self, attacker, is_restand=False):
        if not is_restand:
            self.trigger_effects("OnAttack", attacker)
            
        attacker.soul += self.trigger_step() # 魂点累加（兼容再动）
        
        override_effects = [e for e in attacker.effects if e.trigger == "OverrideAttack" and not e.used]
        if override_effects:
            effect = override_effects[0]
            effect.used = True
            hit = effect.action_func(self, attacker, final_soul=attacker.soul)
        else:
            hit = self.deal_damage(attacker.soul, source_card=attacker)
            
        # 攻击结束阶段 (触发打倒、再动)
        self.trigger_effects("OnAttackEnd", attacker)

# ==========================================
# 2. 效果动作注册表 (Action Registry)
# ==========================================
def action_musashi(engine, source, **kwargs):
    card = engine.reveal_opp_top()
    if card: engine.deal_damage(card["level"] + 1, source_card=source)

def action_dororis(engine, source, **kwargs):
    dmg = kwargs.get("cancelled_damage", 0)
    engine.deal_damage(dmg, source_card=source) 
    targets = [c for c in engine.all_characters if c != source and not any(e.name == "PassTheTorch" for e in c.effects)]
    if targets: targets[0].effects.append(Effect("OnDamageCancel", action_dororis, name="PassTheTorch"))

def action_bottom_mill_burn(engine, source, **kwargs):
    args = kwargs.get("args", {})
    loop_times = args.get("loop_times", 1)
    mill_count = args.get("mill_count", 1)
    check_type = args.get("check_type", "is_cx")       
    burn_logic = args.get("burn_logic", "repeat_fixed")
    burn_amount = args.get("burn_amount", 1)           

    for _ in range(loop_times):
        milled_cards = engine.mill_opp_bottom(mill_count)
        match_count = sum(1 for c in milled_cards if (check_type == "is_cx" and c["is_cx"]) or (check_type == "level_le_0" and c["level"] <= 0))
        if match_count > 0:
            if burn_logic == "repeat_fixed":     
                for _ in range(match_count): engine.deal_damage(burn_amount, source_card=source)
            elif burn_logic == "multiply":       
                engine.deal_damage(match_count * burn_amount, source_card=source)
            elif burn_logic == "if_any":         
                engine.deal_damage(burn_amount, source_card=source)

def action_split_attack(engine, source, **kwargs):
    final_soul = kwargs.get("final_soul", 1)
    for _ in range(final_soul): engine.deal_damage(1, source_card=source)
    return True 

def action_moca(engine, source, **kwargs):
    x = kwargs.get("args", {}).get("amount", 2)
    revealed = []
    for _ in range(x):
        if not engine.opp_deck: engine.refresh_opp()
        if not engine.opp_deck: break
        revealed.append(engine.opp_deck.pop(0))
    cxs = [c for c in revealed if c["is_cx"]]
    normals = [c for c in revealed if not c["is_cx"]]
    engine.opp_waiting_room.extend(cxs)
    engine.opp_deck = normals + engine.opp_deck # 白板放回顶端

def action_player_top_check_burn(engine, source, **kwargs):
    args = kwargs.get("args", {})
    check_count = args.get("amount", 1)         
    is_reveal = args.get("is_reveal", False)    
    check_type = args.get("check_type", "is_cx")
    burn_base = args.get("burn_base", 1)        

    checked_cards = []
    for _ in range(check_count):
        c = engine.pop_player_top()
        if c: checked_cards.append(c)

    if is_reveal:
        engine.player_deck.extend(checked_cards)
        random.shuffle(engine.player_deck)
    else:
        engine.player_waiting_room.extend(checked_cards)

    if check_type == "level":
        lvl_sum = sum(c["level"] for c in checked_cards)
        engine.deal_damage(lvl_sum + burn_base, source_card=source)
    else:
        hits = sum(1 for c in checked_cards if c.get(check_type, False))
        for _ in range(hits): engine.deal_damage(burn_base, source_card=source)

ACTION_REGISTRY = {
    "Burn": lambda args: lambda eng, src, **kw: eng.deal_damage(args.get("amount", 1), source_card=src),
    "Musashi": lambda args: action_musashi,
    "PassTheTorch": lambda args: action_dororis,
    "BottomMillBurn": lambda args: lambda eng, src, **kw: action_bottom_mill_burn(eng, src, args=args, **kw),
    "SplitAttack": lambda args: action_split_attack,
    "ForcedClockBurn": lambda args: lambda eng, src, **kw: eng.deal_damage(args.get("amount", 3), force_clock_level=args.get("force_level", 1), source_card=src),
    "RaDragon": lambda args: lambda eng, src, **kw: (eng.deal_damage(4, source_card=src) if eng.mill_player_top(7) >= 3 else None, eng.anti_compress_opp(3) if eng.mill_player_top(0) >= 4 else None, eng.deal_damage(4, source_card=src) if eng.mill_player_top(0) >= 6 else None), # 简化的拉龙逻辑
    "Moca": lambda args: lambda eng, src, **kw: action_moca(eng, src, args=args, **kw),
    "Restand": lambda args: lambda eng, src, **kw: eng.simulate_attack(src, is_restand=True),
    "ReverseTopDeck": lambda args: lambda eng, src, **kw: eng.opp_deck.insert(0, {"is_cx": False, "level": 1}),
    "ClockKick": lambda args: lambda eng, src, **kw: eng.take_damage(args.get("amount", 1)),
    "OppTopMillBurn": lambda args: lambda eng, src, **kw: eng.deal_damage(sum(1 for _ in range(args.get("amount", 1)) if eng.reveal_opp_top() and eng.opp_waiting_room[-1]["is_cx"]), source_card=src),
    "PlayerTopCheckBurn": lambda args: lambda eng, src, **kw: action_player_top_check_burn(eng, src, args=args, **kw)
}

# ==========================================
# 3. JSON 数据库解析与加载
# ==========================================
def load_db_from_json(json_str):
    raw_cards = json.loads(json_str)
    db = {"无 (Empty)": lambda: None}
    for c_data in raw_cards:
        card_name = c_data["name"]
        def create_card(data=c_data):
            card = Card(name=data["name"], level=data.get("level", 0))
            for eff_data in data.get("effects", []):
                action_name = eff_data["action"]
                if action_name in ACTION_REGISTRY:
                    action_func = ACTION_REGISTRY[action_name](eff_data.get("args", {}))
                    card.effects.append(Effect(
                        trigger=eff_data["trigger"], 
                        action_func=action_func, 
                        name=action_name
                    ))
            return card
        db[card_name] = create_card
    return db

json_file_path = "cards.json"
if os.path.exists(json_file_path):
    with open(json_file_path, "r", encoding="utf-8") as f:
        DB = load_db_from_json(f.read())
else:
    st.error(f"找不到卡牌数据库文件：`{json_file_path}`。")
    st.stop()

# ==========================================
# 4. Streamlit 前端 UI
# ==========================================
st.set_page_config(page_title="WS 斩杀计算器", layout="wide")
st.title("🗡️ Weiss Schwarz 终盘斩杀计算器")

with st.sidebar:
    st.header("🎯 对手状态")
    opp_level = st.number_input("对手 等级 (Level)", 0, 3, 3)
    opp_clock = st.number_input("对手 时计 (Clock)", 0, 6, 0)
    
    st.header("🎴 对手牌库压缩")
    opp_deck_size = st.number_input("对手牌库总张数", 1, 50, 28)
    opp_cx_count = st.number_input("对手剩余 CX 张数", 0, 8, 6)
    
    st.header("🔥 玩家状态")
    p_deck_size = st.number_input("玩家牌库总张数", 1, 50, 30)
    p_trigger = st.number_input("含【魂标】的卡牌数", 0, 50, 8)

st.subheader("⚔️ 构建斩杀盘面（带搜索功能）")
card_names = list(DB.keys())
default_card_name = "[Generic] 纯白板打手 (无效果)"
default_idx = card_names.index(default_card_name) if default_card_name in card_names else 0

st.markdown("#### 🌟 全局光环 / Buff 设定")
buff_col1, buff_col2 = st.columns([1, 2])
with buff_col1:
    apply_global_burn = st.checkbox("✅ 赋予全场：伤害取消时烧 X")
with buff_col2:
    if apply_global_burn:
        global_burn_x = st.number_input("设定烧血数值 X", min_value=1, max_value=7, value=1)
    else:
        global_burn_x = 1 

st.divider()

st.markdown("#### 🥇 前排攻击者 (Front Stage)")
col1, col2, col3 = st.columns(3)
with col1:
    p1_name = st.selectbox("左列卡牌", card_names, index=default_idx)
    p1_soul = st.number_input("平A 基础魂点", 1, 10, 2, key="s1") 
with col2:
    p2_name = st.selectbox("中列卡牌", card_names, index=default_idx)
    p2_soul = st.number_input("平A 基础魂点", 1, 10, 2, key="s2") 
with col3:
    p3_name = st.selectbox("右列卡牌", card_names, index=default_idx)
    p3_soul = st.number_input("平A 基础魂点", 1, 10, 2, key="s3") 

with st.expander("⛺ 后排支援角色 (Back Stage)", expanded=False): 
    bcol1, bcol2 = st.columns(2)
    with bcol1:
        b1_name = st.selectbox("后排左列", card_names, index=0) 
    with bcol2:
        b2_name = st.selectbox("后排右列", card_names, index=0) 

st.divider()
st.markdown("#### ⚙️ 模拟设置")
iterations = st.slider("设定模拟次数", min_value=1000, max_value=10000, value=1000, step=1000)

if st.button(f"🚀 开始蒙特卡洛模拟 ({iterations} 次)", use_container_width=True):
    if opp_cx_count <= opp_deck_size:
        with st.spinner("量子计算机演算中..."):
            start_time = time.time()
            wins = 0
            stop_3_6 = 0 
            
            for _ in range(iterations):
                engine = GameEngine(opp_deck_size, opp_cx_count, opp_level, opp_clock, p_deck_size, p_trigger)
                
                for name, soul in [(p1_name, p1_soul), (p2_name, p2_soul), (p3_name, p3_soul)]:
                    card = DB[name]()
                    if card:
                        card.soul = soul
                        engine.front_row.append(card)
                        
                for name in [b1_name, b2_name]:
                    card = DB[name]()
                    if card:
                        engine.back_row.append(card)

                if apply_global_burn:
                    for card in engine.all_characters:
                        card.effects.append(
                            Effect("OnDamageCancel", lambda eng, src, x=global_burn_x, **kw: eng.deal_damage(x, source_card=src), name="GlobalBuff")
                        )

                engine.run_climax_phase()
                if engine.opp_level >= 4:
                    wins += 1
                    continue
                
                for attacker in engine.front_row:
                    engine.simulate_attack(attacker)
                    if engine.opp_level >= 4:
                        break 
                
                if engine.opp_level >= 4:
                    wins += 1
                elif engine.opp_level == 3 and engine.opp_clock == 6:
                    stop_3_6 += 1
                        
            win_rate = (wins / iterations) * 100
            stop_3_6_rate = (stop_3_6 / iterations) * 100
            end_time = time.time()

        st.success(f"✅ 模拟完成！演算 {iterations} 次耗时 {end_time - start_time:.2f} 秒")
        col_res1, col_res2 = st.columns(2)
        with col_res1:
            st.metric(label="🎯 最终斩杀成功率", value=f"{win_rate:.2f}%")
        with col_res2:
            st.metric(label="💔 停牌于 3级6血 概率", value=f"{stop_3_6_rate:.2f}%") 
            
        st.progress(win_rate / 100)