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
  <li>「ベースマップを生成」を押す。「Basemap」グループが、試行・取込グループの下、自分のレイヤの上に作られます。</li>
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
  <li><b>「地図で露頭を追加」</b>を押し、地図上で露頭をクリックしながら種別（境界／姿勢）・区分（例: <code>A/B</code>、<code>A</code>）・走向傾斜を連続入力します（向きは「走向 N○E/W」「右手系」「傾斜方位」「まとめて入力」から選べます。再クリック／右クリック／Esc で終了）。入れた露頭は地図に T 字で出て、マウスを重ねると区分が分かります。</li>
  <li>走向が磁北基準なら「磁気偏角」を入力します。クリノメーターで補正済みなら 0 にします。</li>
  <li>モデル（<b>平面</b>は表の基準露頭 1 点、<b>境界＋周囲姿勢</b>は表全体）を選び、「地層等高線・境界線を作図」を押します。</li>
</ol>
<p>クリック地点が DEM の空白（NoData）のときは、空白埋めを実行するか、その場で標高を手入力してください。</p>

<h3>6. 過去データや現地アプリ出力を取り込む（副導線）</h3>
<ol>
  <li>折りたたみの<b>「データから読込」</b>を開き、読込元（<b>QGIS の点レイヤ</b>／<b>ファイル［CSV・GPKG・GeoJSON・SHP］</b>／<b>GeoTrail パッケージ (ZIP)</b>）を選びます。</li>
  <li>CSV は QGIS のメニューで点レイヤ化せず直接読み込めます。標高（<code>elevation</code>）、走向（<code>strike</code>）、傾斜（<code>dip</code>）、<code>attitude</code>、<code>kind</code>、<code>label</code> を自動推定し、確認ダイアログで調整できます。</li>
  <li>標高が空の点は DEM から補完し、範囲外や NoData の点は除外理由を通知します。GeoTrail（真北基準）は設定中の磁気偏角に合わせて測定値基準へ換算して表に入れます。</li>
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
