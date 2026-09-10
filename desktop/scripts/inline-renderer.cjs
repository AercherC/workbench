/**
 * 合成单文件 HTML（含内联 CSS/JS、无 CSP）用于无头浏览器截图。
 *
 * 用法：node scripts/inline-renderer.cjs
 * 输出：desktop/out-screenshot/index.html
 */
const fs = require('fs')
const path = require('path')

const ROOT = path.join(__dirname, '..')
const SRC = path.join(ROOT, 'out', 'renderer')
const DST_DIR = path.join(ROOT, 'out-screenshot')
const DST = path.join(DST_DIR, 'index.html')

function readText(p) { return fs.readFileSync(p, 'utf8') }

function main() {
  fs.mkdirSync(DST_DIR, { recursive: true })

  let html = readText(path.join(SRC, 'index.html'))
  // 去掉 CSP meta（file:// 加载内联脚本会被它挡掉）
  html = html.replace(/<meta[^>]*http-equiv="Content-Security-Policy"[^>]*>/i, '')

  const js = readText(path.join(SRC, 'assets', fs.readdirSync(path.join(SRC, 'assets')).find(f => f.endsWith('.js'))))
  const css = readText(path.join(SRC, 'assets', fs.readdirSync(path.join(SRC, 'assets')).find(f => f.endsWith('.css'))))

  // CSS 进 head；script 放到 body 末尾并包 DOMContentLoaded
  html = html.replace(
    /<link\s+rel="stylesheet"[^>]*href="\.\/assets\/[^"]+"[^>]*\/?>/,
    `<style>${css}</style>`
  )
  html = html.replace(
    /<script\s+type="module"[^>]*src="\.\/assets\/[^"]+"[^>]*><\/script>/,
    ''
  )
  // 把 root 之前的 <head>...</head><body> 复原，再追加 script
  html = html.replace(
    /<body>/,
    '<body>\n<script>\nwindow.addEventListener("DOMContentLoaded", function() {\n' + js + '\n});\n</script>'
  )

  fs.writeFileSync(DST, html)
  console.log('OK', DST, fs.statSync(DST).size, 'bytes')
}

main()
