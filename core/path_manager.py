"""
统一路径管理模块
第六轮改造 - 完善PathRoot

功能：
1. 扫描所有硬编码路径
2. 统一迁移到配置中心
3. 提供路径解析和验证

不改变现有代码，通过配置覆盖实现
"""
import os
import re
import sqlite3
from typing import Dict, List, Tuple
from core.config_center import config_center

class PathManager:
    """统一路径管理器 - 集中管理所有路径"""
    
    # 标准路径配置
    STANDARD_PATHS = {
        'workspace_root': '.',
        'data_root': './data',
        'memory_dir': './memory',
        'knowledge_dir': './knowledge',
        'config_dir': './config',
        'skills_dir': './skills',
        'tests_dir': './tests',
        'docs_dir': './docs',
        'queue_dir': './queue',
        'database_file': './data/openclaw.db',
    }
    
    def __init__(self):
        self.config_center = config_center
        self._ensure_paths_in_config()
    
    def _ensure_paths_in_config(self):
        """确保所有标准路径都在配置中心"""
        for key, default_path in self.STANDARD_PATHS.items():
            existing = self.config_center.get(key)
            if existing is None:
                # 未配置，使用默认值
                self.config_center.set(
                    key, default_path, 'string', 
                    '标准路径: %s' % key
                )
    
    def get_path(self, path_key: str) -> str:
        """获取路径 - 优先从配置中心读取"""
        # 从配置中心读取
        path = self.config_center.get(path_key)
        
        # 如果不存在，使用默认值
        if path is None and path_key in self.STANDARD_PATHS:
            path = self.STANDARD_PATHS[path_key]
        
        return path
    
    def set_path(self, path_key: str, path_value: str, description: str = None) -> bool:
        """设置路径"""
        return self.config_center.set(
            path_key, path_value, 'string', 
            description or '自定义路径: %s' % path_key
        )
    
    def scan_hardcoded_paths(self, directory: str = '.') -> List[Dict]:
        """扫描目录中的硬编码路径"""
        hardcoded = []
        
        # 需要扫描的文件类型
        file_patterns = ['*.py', '*.conf', '*.md']
        
        # 路径模式
        path_patterns = [
            r'[\'"]([E-D]:[/\\][^\'"\n]+)[\'"]',  # Windows绝对路径
            r'[\'"](/[^\'"\n]+)[\'"]',  # Linux绝对路径
        ]
        
        for root, dirs, files in os.walk(directory):
            # 跳过某些目录
            if any(skip in root for skip in ['.git', '__pycache__', '.clawhub']):
                continue
            
            for file in files:
                if file.endswith(('.py', '.conf', '.md', '.json')):
                    filepath = os.path.join(root, file)
                    
                    try:
                        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                            content = f.read()
                            lines = content.split('\n')
                            
                            for line_num, line in enumerate(lines, 1):
                                for pattern in path_patterns:
                                    matches = re.finditer(pattern, line)
                                    for match in matches:
                                        path = match.group(1)
                                        # 过滤掉一些常见的非路径字符串
                                        if self._is_valid_path(path):
                                            hardcoded.append({
                                                'file': filepath,
                                                'line': line_num,
                                                'path': path,
                                                'context': line.strip()[:80]
                                            })
                    except Exception as e:
                        pass
        
        return hardcoded
    
    def _is_valid_path(self, path: str) -> bool:
        """判断是否是有效的路径"""
        # 排除一些常见的非路径
        invalid_patterns = [
            'http', 'https', 'www.', '.com', '.org',
            'import ', 'from ', 'def ', 'class ',
            '# ', '// ', '/* ', '* ',
        ]
        
        for pattern in invalid_patterns:
            if pattern in path:
                return False
        
        # 必须包含路径分隔符
        if '/' not in path and '\\' not in path:
            return False
        
        # 长度检查
        if len(path) < 5:
            return False
        
        return True
    
    def generate_path_report(self) -> Dict:
        """生成路径报告"""
        report = {
            'standard_paths': {},
            'configured_paths': {},
            'hardcoded_paths': [],
            'recommendations': []
        }
        
        # 标准路径
        for key, path in self.STANDARD_PATHS.items():
            exists = os.path.exists(path)
            report['standard_paths'][key] = {
                'path': path,
                'exists': exists
            }
        
        # 已配置路径
        all_configs = self.config_center.get_all()
        for key, value in all_configs.items():
            if 'path' in key or 'dir' in key or 'file' in key:
                report['configured_paths'][key] = value
        
        # 扫描硬编码路径（只扫描核心目录）
        hardcoded = self.scan_hardcoded_paths('./core')
        report['hardcoded_paths'] = hardcoded[:20]  # 最多20条
        
        # 生成建议
        if hardcoded:
            report['recommendations'].append(
                '发现 %d 处硬编码路径，建议迁移到配置中心' % len(hardcoded)
            )
        
        return report
    
    def validate_all_paths(self) -> Dict:
        """验证所有路径"""
        results = {
            'valid': [],
            'invalid': [],
            'total': 0
        }
        
        for key in self.STANDARD_PATHS.keys():
            path = self.get_path(key)
            results['total'] += 1
            
            if os.path.exists(path):
                results['valid'].append({
                    'key': key,
                    'path': path,
                    'type': 'file' if os.path.isfile(path) else 'directory'
                })
            else:
                results['invalid'].append({
                    'key': key,
                    'path': path,
                    'suggestion': '创建目录或更新配置'
                })
        
        return results

# 全局实例
path_manager = PathManager()
