pkgname=gog-extractor
pkgver=1.1
pkgrel=1
pkgdesc="GUI zum Entpacken von GOG-Installern (.exe via innoextract, .sh via unzip)"
arch=('any')
url="https://github.com/Schnubbirunkel/gog-extractor"
license=('MIT')
depends=('python' 'tk' 'innoextract' 'unzip')
optdepends=('xdg-utils: Zielordner öffnen')
source=('gog-extractor.py' 'gog-extractor.desktop' 'LICENSE')
sha256sums=('SKIP' 'SKIP' 'SKIP')

package() {
  install -Dm755 gog-extractor.py "$pkgdir/usr/bin/gog-extractor"
  sed -i "s/^VERSION = None$/VERSION = \"$pkgver\"/" "$pkgdir/usr/bin/gog-extractor"
  install -Dm644 gog-extractor.desktop "$pkgdir/usr/share/applications/gog-extractor.desktop"
  install -Dm644 LICENSE "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
