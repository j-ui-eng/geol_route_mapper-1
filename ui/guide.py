# -*- coding: utf-8 -*-
"""In-plugin guide: how to obtain a DEM and use it with GeolRouteMapper."""

from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout

GUIDE_TITLE = "使い方: DEM の追加からベースマップ生成まで"

GUIDE_HTML = """
<h3>0. 全体の流れ</h3>
<ol>
  <li>DEM（標高ラスタ）を入手する</li>
  <li>QGIS に DEM を追加する</li>
  <li>タブ「1. ベースマップ」で DEM を選び、生成する</li>
  <li>タブ「2. 地層モデル」で走向・傾斜から試行する</li>
  <li>タブ「3. 出力」でスマホ用に書き出す</li>
</ol>

<h3>1. DEM を入手する</h3>
<ul>
  <li><b>国土地理院「基盤地図情報 数値標高モデル」</b>（日本国内。5 m / 10 m メッシュ）。
      「基盤地図情報ダウンロードサービス」（fgd.gsi.go.jp）から、調査地域のメッシュを選んで取得します。
      配布形式は JPGIS（GML）の XML です。GeoTIFF への変換には、国土地理院の
      「基盤地図情報標高DEMコンバーター」などを使います。</li>
  <li><b>JAXA ALOS World 3D（AW3D30）</b> や <b>Copernicus DEM</b>（世界中、30 m 前後）は、
      GeoTIFF のまま使えます。</li>
</ul>
<p><b>複数の DEM を VRT で 1 枚にする</b>（調査範囲が複数タイルにまたがるとき）</p>
<ol>
  <li>各タイルを GeoTIFF にしておく（GML はコンバーターで変換）。</li>
  <li>QGIS のメニュー <i>ラスタ → その他 → 仮想ラスタの構築</i> を開く。</li>
  <li>「入力レイヤ」に全タイルを選び、「出力」にファイル名（<code>.vrt</code>）を付けて実行する。</li>
  <li>できた VRT を DEM として選ぶ。元のタイルを移動・削除しないでください（VRT は参照だけを持ちます）。</li>
</ol>

<h3>2. QGIS に DEM を追加する</h3>
<ol>
  <li>メニュー <i>レイヤ → レイヤを追加 → ラスタレイヤを追加</i>（<code>Ctrl+Shift+R</code>）を開く。</li>
  <li>ソースに DEM ファイル（<code>.tif</code> など）を指定して「追加」。</li>
  <li>レイヤを右クリック → <i>プロパティ → 情報</i> で、座標系（CRS）と値の範囲を確認する。
      標高が極端に大きい値や負の値（-9999 など）は、欠損値の設定を確認してください。</li>
</ol>

<h3>3. 座標系について</h3>
<ul>
  <li>DEM が <b>地理座標系</b>（度単位、EPSG:4326 など）の場合、プラグインが調査地域の
      <b>UTM 座標系へ自動変換</b>します。事前の変換は不要です。</li>
  <li>投影座標系（メートル単位）の DEM は、そのまま使います。</li>
</ul>

<h3>4. プラグインでベースマップを生成する</h3>
<ol>
  <li>タブ「1. ベースマップ」の「入力DEM」に、追加した DEM を選ぶ。</li>
  <li>「対象範囲」で、地図で指定、今の表示範囲、全体、のどれかを選ぶ。
      広い DEM は範囲を絞ると速くなります。</li>
  <li>計曲線（既定 50 m）、主曲線（既定 10 m）、補助曲線（細曲線、既定 1 m）の間隔と、標高ラベルを設定する。
      印刷して書き込む地図なので、線は薄い灰色で、補助曲線は極細です。</li>
  <li>「ベースマップを生成」を押す。「Basemap」グループが、レイヤツリーの最上部に作られます。</li>
  <li>道路は国土地理院ベクトルタイルか OpenStreetMap から取得します（取得元を選べます）。
      どちらも失敗したときは、手持ちの道路ファイル（GeoJSON / GeoPackage / Shapefile など）を選べます。
      地図を人に渡すときは、出典を明記してください。</li>
</ol>

<p><b>DEM の空白（NoData）を埋める</b>: 「DEM の空白を補間して埋める」を入れると、再投影の前に欠損セルを
周囲の標高で補間します。<b>内陸の小さな欠損向け</b>です。海岸線やデータ外縁の NoData も、
最大検索距離（画素）の分だけ埋まるため、海側が陸の標高になることがあります。
補間した DEM は「&lt;名前&gt;_filled」として追加され、元の DEM は変わりません。</p>

<h3>5. 地層モデルを試す（タブ「2. 地層モデル」）</h3>
<ol>
  <li>モデルは選んだ DEM の全域で計算します。広い DEM は、事前に切り抜くと速くなります。</li>
  <li>露頭を、地図クリック、点レイヤからの読込、数値入力のいずれかで指定する。</li>
  <li>走向が磁北基準なら「磁気偏角」を入力する。クリノメーターで補正済みなら 0 にする。</li>
  <li>「地層等高線・境界線を作図」を押す。露頭レイヤの標高差が大きいときは、入力とモデルを見直す。</li>
</ol>
<p>モデルは、露頭が 1 点なら平面、境界と周囲の姿勢があれば「境界＋周囲姿勢」です。表に種別（境界／姿勢）と区分（A/B や A）を入れます。</p>

<h3>6. 現地調査のあとに点データを取り込む</h3>
<ol>
  <li>調査で得た走向・傾斜を、点レイヤ（GeoPackage / Shapefile / GeoJSON）か CSV にまとめる。
      CSV は <i>レイヤ → レイヤを追加 → delimited text レイヤを追加</i> で点レイヤにする
      （X・Y の列と座標系を指定）。</li>
  <li>列は、標高（<code>elevation</code>）、走向（<code>strike</code>）、傾斜（<code>dip</code>）の名前にしておくと自動で対応します。
      「N30E 50W」のような 1 列の記法は <code>attitude</code> 列に入れます。標高が空なら DEM から取ります。</li>
  <li>タブ「2. 地層モデル」で、点レイヤを選び「読み込む（選択がなければ全点）」を押す
      （一部だけ使うときは、先に地物を選択しておく）。GeoTrail の ZIP は「GeoTrail (ZIP) をグループで読込」を使う。</li>
  <li>取り込みで読めなかった地物は、理由が通知されます。表の行は、あとから手で直せます。</li>
</ol>
<p>作図される線は入力した露頭からの仮説です。野外で確認してから使ってください。</p>

<h3>うまくいかないとき</h3>
<ul>
  <li><b>DEM が選べない</b>: ラスタレイヤとして追加されているか確認してください。</li>
  <li><b>等高線が混み合う</b>: 「補助曲線（細曲線）を生成する」を外すか、間隔を広げてください。</li>
  <li><b>生成が遅い</b>: DEM の範囲が広すぎる可能性があります。調査範囲で切り出してください。</li>
</ul>
"""


class DemGuideDialog(QDialog):
    """Dialog showing the DEM setup guide."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(GUIDE_TITLE)
        self.resize(560, 640)
        layout = QVBoxLayout(self)
        browser = QTextBrowser(self)
        browser.setOpenExternalLinks(True)
        browser.setHtml(GUIDE_HTML)
        layout.addWidget(browser)
        buttons = QDialogButtonBox(QDialogButtonBox.Close, self)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
