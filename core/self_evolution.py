"""
自我进化引擎 v1.0 — Hermes 式学习闭环移植到 OpenClaw

核心循环:
  K2.6分析 → 检测高胜率模式 → 自动创建Skill → 
  下次自动加载 → 使用中改进 → Skill变精准
"""
import sys, os, json, re
from datetime import datetime, timedelta

sys.path.insert(0, '.')

SKILLS_DIR = './skills/auto_evolved'
LESSONS_PATH = './lessons.md'
MEMORY_DIR = './memory'

# ── 核心: 检测值得固化的分析模式 ──
PATTERN_DETECTORS = {
    'ma_sticky_breakout': {
        'name': '均线粘合突破',
        'triggers': ['均线粘合', 'MA5=MA20', '粘合'],
        'min_confidence': 3,  # 出现3次以上才固化
        'skill_template': 'ma_breakout_scanner',
    },
    'l2_reversal': {
        'name': 'L2资金反转',
        'triggers': ['L2净流入', 'L2流出转流入', 'L2转正'],
        'min_confidence': 3,
        'skill_template': 'l2_reversal_detector',
    },
    'sector_rotation': {
        'name': '板块轮动',
        'triggers': ['板块主升', '板块启动期', '轮动'],
        'min_confidence': 2,
        'skill_template': 'sector_rotation_tracker',
    },
}


def analyze_lessons_for_patterns():
    """分析 lessons.md，发现重复模式 → 触发Skill创建"""
    if not os.path.exists(LESSONS_PATH):
        return []
    
    with open(LESSONS_PATH, encoding='utf-8') as f:
        content = f.read()
    
    discovered = []
    for pattern_id, config in PATTERN_DETECTORS.items():
        count = 0
        for trigger in config['triggers']:
            count += len(re.findall(trigger, content))
        
        if count >= config['min_confidence']:
            # 检查是否已有对应Skill
            skill_dir = os.path.join(SKILLS_DIR, config['skill_template'])
            if not os.path.exists(skill_dir):
                discovered.append({
                    'pattern': config['name'],
                    'count': count,
                    'template': config['skill_template'],
                })
    
    return discovered


def create_skill_from_pattern(pattern: dict) -> bool:
    """根据检测到的模式自动创建Skill，遵循AgentSkills开放标准"""
    template = pattern['template']
    skill_dir = os.path.join(SKILLS_DIR, template)
    os.makedirs(skill_dir, exist_ok=True)
    os.makedirs(os.path.join(skill_dir, 'scripts'), exist_ok=True)
    os.makedirs(os.path.join(skill_dir, 'references'), exist_ok=True)
    
    skill_md = os.path.join(skill_dir, 'SKILL.md')
    today = datetime.now().strftime('%Y-%m-%d')
    
    # AgentSkills 标准 frontmatter
    frontmatter = f"""---
name: {template}
description: 自动进化的{pattern['pattern']}检测器 — 由系统从{pattern['count']}次成功预判中自动创建
version: "0.1.0"
license: MIT
auto_evolved: true
evolved_from: "{pattern['pattern']}"
evolved_count: {pattern['count']}
created: "{today}"
---"""
    
    if template == 'ma_breakout_scanner':
        body = f"""# 均线粘合突破扫描器

**系统自动创建** — 从 {pattern['count']} 次均线粘合+突破的成功预判中学习

## 触发条件
- MA5/MA20粘合(偏离<2%)
- 5日振幅<8%
- L2最近3日净流入

## 执行流程
1. 每小时全池扫描
2. 得分>=6 → 自动推送K2.6分析
3. K2.6结论 → 飞书群推送

## 历史进化
- v0.1.0 ({today}): 从{pattern['count']}次成功案例自动创建

## 相关案例
<!-- 系统会自动更新 -->"""
    else:
        body = f"""# {pattern['name']}

**系统自动创建** — 从 {pattern['count']} 次历史出现中学习

## 触发条件
{pattern['triggers'][:3]}

## 执行流程
1. 检测触发条件
2. K2.6分析
3. 推群

## 使用方式
不直接调用，由 self_evolution 引擎自动管理
"""
    
    with open(skill_md, 'w', encoding='utf-8') as f:
        f.write(frontmatter + '\n' + body)
    
    # 创建 README（跨平台安装说明）
    readme = os.path.join(skill_dir, 'README.md')
    with open(readme, 'w', encoding='utf-8') as f:
        f.write(f"""# {pattern['name']}

自动由童心A股系统进化引擎生成。
不单独安装，由系统自动加载。

## 安装
```bash
# 已自动集成，无需手动安装
```
""")
    
    # 记录进化日志
    evolution_log = os.path.join(SKILLS_DIR, 'evolution.json')
    log = []
    if os.path.exists(evolution_log):
        with open(evolution_log) as f:
            log = json.load(f)
    log.append({
        'action': 'created',
        'skill': template,
        'pattern': pattern['pattern'],
        'count': pattern['count'],
        'time': datetime.now().isoformat(),
    })
    with open(evolution_log, 'w') as f:
        json.dump(log, f, ensure_ascii=False, indent=2)
    
    return True


def improve_skill(skill_name: str, feedback: str):
    """根据使用反馈改进Skill版本"""
    skill_dir = os.path.join(SKILLS_DIR, skill_name)
    skill_md = os.path.join(skill_dir, 'SKILL.md')
    
    if not os.path.exists(skill_md):
        return False
    
    with open(skill_md, encoding='utf-8') as f:
        content = f.read()
    
    # 更新版本号
    import re
    version_match = re.search(r'version: "(\d+)\.(\d+)\.(\d+)"', content)
    if version_match:
        major, minor, patch = int(version_match.group(1)), int(version_match.group(2)), int(version_match.group(3))
        new_version = f'{major}.{minor}.{patch + 1}'
        content = content.replace(f'version: "{version_match.group(0)[10:-1]}"', f'version: "{new_version}"')
    
    # 追加改进记录
    today = datetime.now().strftime('%Y-%m-%d')
    content += f'\n## v{new_version} ({today})\n{feedback}\n'
    
    with open(skill_md, 'w', encoding='utf-8') as f:
        f.write(content)
    
    # 记录进化日志
    evolution_log = os.path.join(SKILLS_DIR, 'evolution.json')
    log = []
    if os.path.exists(evolution_log):
        with open(evolution_log) as f:
            log = json.load(f)
    log.append({
        'action': 'improved',
        'skill': skill_name,
        'version': new_version,
        'feedback': feedback[:100],
        'time': datetime.now().isoformat(),
    })
    with open(evolution_log, 'w') as f:
        json.dump(log, f, ensure_ascii=False, indent=2)
    
    return True


def evolution_cycle():
    """完整的进化周期 — 每天收盘后运行"""
    os.makedirs(SKILLS_DIR, exist_ok=True)
    
    # 1. 分析模式
    patterns = analyze_lessons_for_patterns()
    
    # 2. 创建新Skill
    created = []
    for p in patterns:
        if create_skill_from_pattern(p):
            created.append(p['template'])
    
    # 3. 获得进化状态
    evolution_log = os.path.join(SKILLS_DIR, 'evolution.json')
    total_evolutions = 0
    if os.path.exists(evolution_log):
        with open(evolution_log) as f:
            total_evolutions = len(json.load(f))
    
    # 4. 检查现有Skill是否需要改进
    existing = []
    if os.path.exists(SKILLS_DIR):
        for d in os.listdir(SKILLS_DIR):
            if d.startswith('.'): continue
            skill_path = os.path.join(SKILLS_DIR, d, 'SKILL.md')
            if os.path.exists(skill_path):
                existing.append(d)
    
    return {
        'patterns_found': len(patterns),
        'skills_created': created,
        'total_evolutions': total_evolutions,
        'existing_skills': existing,
        'timestamp': datetime.now().isoformat(),
    }


if __name__ == '__main__':
    import json as j
    result = evolution_cycle()
    print(j.dumps(result, ensure_ascii=False, indent=2))
