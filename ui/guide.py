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
  <li>調査範囲が複数タイルにまたがるときは、QGIS で
      <i>ラスタ → その他 → 仮想ラスタの構築</i>（または「マージ」）で 1 枚にまとめます。</li>
</ul>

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
  <li>主曲線・計曲線の間隔、沢の閾値、<b>平地除外の傾斜閾値</b>、標高ラベルを設定する。
      平野に沢が出る場合は傾斜閾値を上げ、山の沢が途切れる場合は下げます。</li>
  <li>「ベースマップを生成」を押す。「Basemap」グループが作られます。</li>
  <li>道路は国土地理院ベクトルタイルか OpenStreetMap から取得します（取得元を選べます）。
      どちらも失敗したときは、手持ちの道路ファイル（GeoJSON / GeoPackage / Shapefile など）を選べます。
      地図を人に渡すときは、出典を明記してください。</li>
</ol>

<h3>5. 地層モデルを試す（タブ「2. 地層モデル」）</h3>
<ol>
  <li>パネル上部の「調査範囲」で範囲を選ぶ。「登録」で名前を付けておくと使い回せます。</li>
  <li>露頭を、地図クリック、点レイヤからの読込、数値入力のいずれかで指定する。</li>
  <li>走向が磁北基準なら「磁気偏角」を入力する。クリノメーターで補正済みなら 0 にする。</li>
  <li>「地層等高線・境界線を作図」を押す。露頭レイヤの標高差が大きいときは、入力とモデルを見直す。</li>
  <li>「出力の指定」の「外挿とみなす距離」で、露頭から遠い部分を破線にできる。</li>
  <li>「断面」で測線を指定すると、地表と地層面、近くの露頭の見かけ傾斜を表示できる。</li>
</ol>
<p>作図される線は入力した露頭からの仮説です。野外で確認してから使ってください。</p>

<h3>うまくいかないとき</h3>
<ul>
  <li><b>DEM が選べない</b>: ラスタレイヤとして追加されているか確認してください。</li>
  <li><b>沢が出ない</b>: 「集水域閾値」を下げるか、「平地除外の傾斜閾値」を下げてください。
      沢の抽出には QGIS の GRASS プロバイダが必要です（プロセシング設定で有効か確認）。</li>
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
