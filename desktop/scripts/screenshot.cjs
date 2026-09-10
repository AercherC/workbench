/**
 * D2 截图脚本 — Chrome headless + 内联单文件 HTML（file://）
 *
 * 用法：
 *   npm run build
 *   node scripts/inline-renderer.cjs
 *   bash scripts/screenshot.sh
 *
 * 输出：desktop/shots/<w>x<h>@<scale>/<scenario>.png
 *
 * 为什么不用 Electron：本沙箱下 Electron 反复销毁/重建 BrowserWindow 会让
 * 网络栈失效（ERR_FAILED）。Chrome headless 单进程单次任务更稳。
 */
const fs = require('fs')
const path = require('path')
const os = require('os')
const { spawnSync } = require('child_process')

const { join } = path
const ROOT = join(__dirname, '..')
const RENDERER = join(ROOT, 'out', 'renderer')
const OUT_DIR = join(ROOT, 'shots')

const CHROME = process.env.CHROME_PATH || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'

// 配置矩阵：分辨率 × 缩放 × 场景
// 1440x900@1 跑全 7 场景（D2 §14 主交付）；其他组合跑代表性 3 场景验证排版
const CONFIGS = [
  { w: 1440, h: 900, scale: 1.0, scenarios: ['empty', 'chat', 'running', 'permission', 'completed', 'failed', 'disconnected'] },
  { w: 1280, h: 720, scale: 1.0, scenarios: ['empty', 'permission', 'completed'] },
  { w: 1920, h: 1080, scale: 1.0, scenarios: ['empty', 'permission', 'completed'] },
  { w: 1440, h: 900, scale: 1.25, scenarios: ['empty', 'permission', 'completed'] },
  { w: 1440, h: 900, scale: 1.5, scenarios: ['empty', 'permission', 'completed'] }
]

const sleep = ms => new Promise(r => setTimeout(r, ms))

async function shoot({ w, h, scale, scenarios }) {
  const dir = join(OUT_DIR, `${w}x${h}@${scale}`)
  fs.mkdirSync(dir, { recursive: true })

  const base = `file:///${RENDERER.replace(/\\/g, '/')}/index.html`
  // 重要：渲染产物由 inline-renderer.cjs 生成到 out-screenshot/，
  // 这里指向 out-screenshot 因为我们剥离了 CSP 头
  const indexHtml = join(ROOT, 'out-screenshot', 'index.html')
  if (!fs.existsSync(indexHtml)) {
    console.error('未找到 out-screenshot/index.html，请先运行 node scripts/inline-renderer.cjs')
    process.exit(1)
  }
  const url = `file:///${indexHtml.replace(/\\/g, '/')}`

  const results = []
  for (const sc of scenarios) {
    const out = join(dir, `${sc}.png`)
    fs.rmSync(out, { force: true })
    const tmp = join(os.tmpdir(), `kama-${w}-${h}-${scale}-${sc}.png`)
    fs.rmSync(tmp, { force: true })

    const args = [
      '--headless=new', '--no-sandbox', '--disable-gpu', '--hide-scrollbars',
      `--window-size=${w},${h}`,
      `--force-device-scale-factor=${scale}`,
      '--virtual-time-budget=4000',
      '--allow-file-access-from-files',
      `--screenshot=${tmp}`,
      `--user-data-dir=${join(os.tmpdir(), `chrome-${w}-${h}-${scale}-${sc}-${Date.now()}`)}`,
      `${url}#scenario=${sc}`
    ]
    const r = spawnSync(CHROME, args, { stdio: 'ignore', timeout: 30000 })
    if (r.status === 0 && fs.existsSync(tmp)) {
      fs.copyFileSync(tmp, out)
      results.push({ ok: true, file: out, size: fs.statSync(out).size })
    } else {
      results.push({ ok: false, scenario: sc, status: r.status })
    }
    await sleep(200)
  }
  return results
}

async function main() {
  fs.rmSync(OUT_DIR, { recursive: true, force: true })
  fs.mkdirSync(OUT_DIR, { recursive: true })

  let ok = 0, fail = 0
  for (const cfg of CONFIGS) {
    console.log(`\n=== ${cfg.w}x${cfg.h}@${cfg.scale} ===`)
    const results = await shoot(cfg)
    for (const r of results) {
      if (r.ok) { ok++; console.log(`  OK ${r.file} (${r.size} B)`) }
      else { fail++; console.error(`  FAIL scenario=${r.scenario}`) }
    }
  }

  console.log(`\nsummary: ok=${ok} fail=${fail}`)
  console.log('tree:')
  for (const f of sortByName(walk(OUT_DIR))) console.log(`  ${f}`)
}

function walk(dir) {
  const out = []
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = join(dir, e.name)
    if (e.isDirectory()) out.push(...walk(p))
    else out.push(p)
  }
  return out
}
function sortByName(arr) { return [...arr].sort() }

main().catch(e => { console.error(e); process.exit(1) })
  } finally {
    app.quit()
  }
})

app.on('window-all-closed', () => app.quit())

