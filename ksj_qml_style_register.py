# -*- coding: utf-8 -*-
"""
国土数値情報QML スタイル一括登録（プロセシングツール用スクリプト）

プロセシングツールボックスの「スクリプト > 国土数値情報 >
国土数値情報スタイル一括登録」として登録されます。

使い方:
  1. 国土数値情報のレイヤを読み込み、レイヤパネルで選択する
  2. プロセシングツールボックスからこのツールを実行する
     （対象レイヤには、レイヤパネルで選択中のレイヤが初期表示されます）
  3. 属性名・ジオメトリ・レイヤ名・属性値からデータの種類を自動判別し、
     そのレイヤ用のQMLを全部、名前付きスタイルとして一括登録します
  4. 以後はレイヤを右クリック → スタイル → スタイル名で切り替えられます

QMLフォルダの場所は、次の順で自動的に探します（フォルダ指定は不要です）。
  - このスクリプトと同じフォルダにある「KSJ_QML」フォルダ
  - このスクリプト自体が「国土数値情報QML」フォルダの中にある場合
  - QGISプロファイルの processing/scripts/KSJ_QML
  - 前回見つかった場所（QGIS設定に保存）
見つからない場合だけ、「QMLフォルダ」パラメータで一度指定してください。
次回からは自動で使われます。
"""
import glob
import os
import re
import xml.etree.ElementTree as ET

from qgis.core import (
    QgsApplication,
    QgsMapLayer,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingException,
    QgsProcessingOutputString,
    QgsProcessingParameterFile,
    QgsProcessingParameterString,
    QgsProcessingParameterMapLayer,
    QgsSettings,
    QgsWkbTypes,
)

# LAYER_NO（土地利用基本計画図系）の値とレイヤ名の対応
LAYER_NO_NAMES = {
    '01': '都市地域', '02': '市街化区域', '03': '市街化調整区域',
    '04': 'その他用途地域', '05': '農業地域', '06': '農用地区域',
    '07': '森林地域', '08': '国有林', '09': '地域森林計画対象民有林',
    '10': '保安林', '11': '自然公園地域', '12': '特別地域',
    '13': '特別保護地区', '14': '自然保全地域',
    '15': '原生自然環境保全地域', '16': '特別地区',
}

GEOM_SUFFIXES = ('_ポリゴン', '_ライン', '_ポイント')


def _is_qml_root(path):
    """国土数値情報QMLフォルダ（カテゴリフォルダの親）かどうか"""
    if not path or not os.path.isdir(path):
        return False
    if os.path.isfile(os.path.join(path, 'QML一覧_全カテゴリ.csv')):
        return True
    # カテゴリフォルダが並んでいて、配下に基本QMLがあるか
    try:
        entries = os.listdir(path)
    except OSError:
        return False
    cats = [e for e in entries
            if os.path.isdir(os.path.join(path, e)) and '国土数値情報QML_' in e]
    if len(cats) >= 3:
        return True
    return False


def find_qml_root(explicit=None):
    candidates = []
    if explicit:
        candidates += [explicit, os.path.join(explicit, '国土数値情報QML'),
                       os.path.join(explicit, 'KSJ_QML')]
    env = os.environ.get('KSJ_QML_ROOT')
    if env:
        candidates += [env, os.path.join(env, '国土数値情報QML'),
                       os.path.join(env, 'KSJ_QML')]
    script_dir = os.path.dirname(os.path.abspath(__file__))
    candidates += [
        os.path.join(script_dir, 'KSJ_QML'),
        os.path.join(script_dir, '国土数値情報QML'),
        script_dir,
        os.path.join(os.path.dirname(script_dir), 'KSJ_QML'),
        os.path.join(os.path.dirname(script_dir), '国土数値情報QML'),
        os.path.dirname(script_dir),
    ]
    settings = QgsSettings()
    saved = settings.value('ksj_qml/root', '')
    if saved:
        candidates.append(saved)
    try:
        profile = QgsApplication.qgisSettingsDirPath()
        candidates.append(os.path.join(
            profile, 'processing', 'scripts', 'KSJ_QML'))
        candidates.append(os.path.join(
            profile, 'processing', 'scripts', '国土数値情報QML'))
    except Exception:
        pass
    for cand in candidates:
        if _is_qml_root(cand):
            settings.setValue('ksj_qml/root', cand)
            return cand
    return None


def _norm(text):
    return re.sub(r'[\s_\-・（）()]+', '', str(text)).lower()


def _leaf_name(folder):
    name = os.path.basename(folder)
    for suffix in GEOM_SUFFIXES:
        if name.endswith(suffix):
            name = name[:-len(suffix)]
    return name


class StyleSet:
    """1レイヤ分のQMLセット（基本QMLのあるフォルダ）"""
    def __init__(self, folder, root):
        self.folder = folder
        self.rel = os.path.relpath(folder, root)
        self.leaf = _leaf_name(folder)
        self.qml_files = sorted(glob.glob(os.path.join(folder, '*.qml')))
        self.fields = []      # シェープ属性名
        self.aliases = []     # 日本語属性名
        self.symbol_type = None
        basic = [q for q in self.qml_files
                 if os.path.basename(q).startswith('00_')]
        if basic:
            self._parse_basic(basic[0])

    def _parse_basic(self, path):
        try:
            tree = ET.parse(path)
        except ET.ParseError:
            return
        root = tree.getroot()
        for alias in root.iter('alias'):
            if alias.get('field'):
                self.fields.append(alias.get('field'))
                if alias.get('name'):
                    self.aliases.append(alias.get('name'))
        sym = root.find('.//renderer-v2/symbols/symbol')
        if sym is not None:
            self.symbol_type = sym.get('type')

    @property
    def geometry(self):
        return {'fill': 'polygon', 'line': 'line',
                'marker': 'point'}.get(self.symbol_type)


def build_index(root):
    sets = []
    for dirpath, _dirs, files in os.walk(root):
        if any(f.startswith('00_') and f.endswith('.qml') for f in files):
            sets.append(StyleSet(dirpath, root))
    return sets


def _sample_values(layer, limit=200):
    """先頭地物の属性値を文字列で集める（判別の手がかり用）"""
    values = set()
    field_names = [f.name() for f in layer.fields()]
    try:
        for i, feat in enumerate(layer.getFeatures()):
            if i >= limit:
                break
            for name in field_names:
                v = feat[name]
                if v is not None and str(v).strip():
                    values.add(str(v).strip())
    except Exception:
        pass
    return values


def _layer_no_hint(layer):
    idx = layer.fields().indexFromName('LAYER_NO')
    if idx < 0:
        # 大文字小文字違い
        for i, f in enumerate(layer.fields()):
            if f.name().lower() == 'layer_no':
                idx = i
                break
    if idx < 0:
        return None
    try:
        for feat in layer.getFeatures():
            v = feat[idx]
            if v is not None and str(v).strip():
                key = str(v).strip().split('.')[0].zfill(2)
                return LAYER_NO_NAMES.get(key)
    except Exception:
        pass
    return None


def detect_style_set(layer, style_sets, keyword=''):
    geom = {QgsWkbTypes.PolygonGeometry: 'polygon',
            QgsWkbTypes.LineGeometry: 'line',
            QgsWkbTypes.PointGeometry: 'point'}.get(layer.geometryType())
    layer_fields = [f.name() for f in layer.fields()]
    layer_fields_norm = {_norm(f) for f in layer_fields}
    haystack = _norm(layer.name() + ' ' + str(layer.source()))
    keyword_norm = _norm(keyword) if keyword else ''
    sample_values = None
    layer_no_name = _layer_no_hint(layer)

    scored = []
    for ss in style_sets:
        if ss.geometry and geom and ss.geometry != geom:
            continue
        if not ss.fields:
            continue
        matched = 0
        for field, alias in zip(ss.fields, ss.aliases + [''] * len(ss.fields)):
            if _norm(field) in layer_fields_norm or \
                    (alias and _norm(alias) in layer_fields_norm):
                matched += 1
        ratio = matched / len(ss.fields)
        if ratio < 0.6 or matched == 0:
            continue
        score = ratio * 100 + matched
        # レイヤ名・ファイル名にデータ名やレイヤ名が含まれるか
        for token in [ss.leaf] + ss.rel.split(os.sep):
            token_clean = re.sub(r'^[A-Za-z0-9\-]+_', '', token)
            token_norm = _norm(token_clean)
            if len(token_norm) >= 3 and token_norm in haystack:
                score += 25
            code = token.split('_')[0]
            if re.fullmatch(r'[A-Za-z][A-Za-z0-9\-]*\d[A-Za-z0-9\-]*',
                            code) and _norm(code) in haystack:
                score += 15
        if keyword_norm and keyword_norm in _norm(ss.rel):
            score += 60
        if layer_no_name and ss.leaf == layer_no_name:
            score += 40
        scored.append([score, matched, ratio, ss])

    if not scored:
        return None, []

    # 上位が拮抗している場合は属性値で絞り込む
    scored.sort(key=lambda x: -x[0])
    if len(scored) > 1 and scored[0][0] - scored[1][0] < 10:
        if sample_values is None:
            sample_values = _sample_values(layer)
        values_norm = {_norm(v) for v in sample_values}
        for entry in scored[:10]:
            ss = entry[3]
            if _norm(ss.leaf) in values_norm:
                entry[0] += 30
            # 属性値にレイヤ名が含まれる（例: DistType=用途地域）
            for v in values_norm:
                if len(v) >= 3 and _norm(ss.leaf) == v:
                    entry[0] += 10
                    break
        scored.sort(key=lambda x: -x[0])

    top = scored[0]
    candidates = [(s[0], s[3].rel) for s in scored[:5]]
    if len(scored) > 1 and top[0] - scored[1][0] < 5:
        return None, candidates
    return top[3], candidates


def register_styles(layer, folder):
    qml_files = sorted(glob.glob(os.path.join(folder, '*.qml')))
    sm = layer.styleManager()
    registered = []
    for path in qml_files:
        name = os.path.splitext(os.path.basename(path))[0]
        if name != sm.currentStyle():
            if name in sm.styles():
                sm.removeStyle(name)
            if not sm.addStyleFromLayer(name):
                continue
            sm.setCurrentStyle(name)
        _msg, ok = layer.loadNamedStyle(path)
        if ok:
            registered.append(name)
    for name in registered:
        if name.startswith('00_'):
            sm.setCurrentStyle(name)
            break
    layer.triggerRepaint()
    return registered


class KsjQmlStyleRegisterAlgorithm(QgsProcessingAlgorithm):
    INPUT = 'INPUT'
    KEYWORD = 'KEYWORD'
    QML_ROOT = 'QML_ROOT'
    OUTPUT = 'OUTPUT'

    def name(self):
        return 'ksj_qml_style_register'

    def displayName(self):
        return '国土数値情報スタイル一括登録'

    def group(self):
        return '国土数値情報'

    def groupId(self):
        return 'ksj'

    def shortHelpString(self):
        return (
            '選択中の国土数値情報レイヤの種類を属性名・ジオメトリ・'
            'レイヤ名・属性値から自動判別し、そのレイヤ用のQMLを全部、'
            '名前付きスタイルとして一括登録します。\n\n'
            '対象レイヤには、レイヤパネルで選択中のレイヤが初期表示されます。\n'
            '登録後はレイヤを右クリック → スタイル から切り替えられます。\n\n'
            '自動判別できない場合は、レイヤ名にデータ名（例: 森林地域、用途地域）を'
            '含めるか、「データ名の手がかり」にキーワードを入れて再実行してください。'
        )

    def flags(self):
        # レイヤのスタイルを直接変更するためメインスレッドで実行する
        return super().flags() | QgsProcessingAlgorithm.FlagNoThreading

    def createInstance(self):
        return KsjQmlStyleRegisterAlgorithm()

    def initAlgorithm(self, config=None):
        # optionalにしないことで、ダイアログに対象レイヤとして
        # レイヤパネルで選択中のレイヤが初期表示される
        self.addParameter(QgsProcessingParameterMapLayer(
            self.INPUT, '対象レイヤ'))
        self.addParameter(QgsProcessingParameterString(
            self.KEYWORD, 'データ名の手がかり（自動判別できない場合のみ）',
            optional=True))
        param = QgsProcessingParameterFile(
            self.QML_ROOT,
            'QMLフォルダ（通常は指定不要。初回に見つからない場合のみ）',
            behavior=QgsProcessingParameterFile.Folder, optional=True)
        param.setFlags(param.flags() |
                       QgsProcessingParameterFile.FlagAdvanced)
        self.addParameter(param)
        self.addOutput(QgsProcessingOutputString(
            self.OUTPUT, '判別結果'))

    def processAlgorithm(self, parameters, context, feedback):
        layer = self.parameterAsLayer(parameters, self.INPUT, context)
        if layer is None:
            try:
                from qgis.utils import iface
                layer = iface.activeLayer() if iface else None
            except Exception:
                layer = None
        if layer is not None and layer.type() == QgsMapLayer.RasterLayer:
            # ラスタの場合は土地利用細分メッシュ（ラスタ版）用QMLを登録
            return self._process_raster(
                layer,
                self.parameterAsString(parameters, self.QML_ROOT, context),
                feedback)
        if layer is None or layer.type() != QgsMapLayer.VectorLayer:
            raise QgsProcessingException(
                '対象レイヤが選択されていません。'
                '国土数値情報のレイヤを選択してから実行してください。')

        root = find_qml_root(
            self.parameterAsString(parameters, self.QML_ROOT, context))
        if not root:
            raise QgsProcessingException(
                '国土数値情報QMLフォルダが見つかりませんでした。'
                '「QMLフォルダ」パラメータで一度だけフォルダを指定してください。'
                '次回からは自動で使われます。')
        feedback.pushInfo(f'QMLフォルダ: {root}')

        keyword = self.parameterAsString(parameters, self.KEYWORD, context)
        style_sets = build_index(root)
        feedback.pushInfo(f'QMLセット: {len(style_sets)}レイヤ分')
        detected, candidates = detect_style_set(layer, style_sets, keyword)
        if detected is None:
            if candidates:
                lines = '\n'.join(f'  - {rel}' for _s, rel in candidates)
                raise QgsProcessingException(
                    'データの種類を1つに絞り込めませんでした。候補:\n'
                    f'{lines}\n'
                    'レイヤ名にデータ名を含めるか、'
                    '「データ名の手がかり」にキーワードを入れて再実行してください。')
            raise QgsProcessingException(
                '対応するQMLが見つかりませんでした。'
                '国土数値情報のレイヤかどうか、属性名を確認してください。')

        feedback.pushInfo(f'判別結果: {detected.rel}')
        registered = register_styles(layer, detected.folder)
        feedback.pushInfo(
            f'{len(registered)}件のスタイルを登録しました: '
            + '、'.join(registered))
        feedback.pushInfo(
            'レイヤを右クリック → スタイル から切り替えられます。')
        return {self.OUTPUT: f'{detected.rel}（{len(registered)}スタイル）'}

    def _process_raster(self, layer, qml_root_param, feedback):
        root = find_qml_root(qml_root_param)
        if not root:
            raise QgsProcessingException(
                '国土数値情報QMLフォルダが見つかりませんでした。')
        raster_qmls = []
        for dirpath, _dirs, files in os.walk(root):
            for f in files:
                if f.endswith('.qml') and 'ラスタ' in f:
                    raster_qmls.append(os.path.join(dirpath, f))
        if not raster_qmls:
            raise QgsProcessingException('ラスタ用QMLが見つかりませんでした。')
        folder = os.path.dirname(raster_qmls[0])
        registered = register_styles(layer, folder)
        feedback.pushInfo(
            '土地利用細分メッシュ（ラスタ版）用スタイルを登録しました: '
            + '、'.join(registered))
        return {self.OUTPUT: f'ラスタ用（{len(registered)}スタイル）'}
