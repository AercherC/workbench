import net from 'node:net'

const HOST = '127.0.0.1'
const PORT = Number(process.env.KAMA_SMOKE_PORT || 7441)
const req = JSON.stringify({ jsonrpc: '2.0', id: 'p1', method: 'core.ping', params: { client: 'probe' } })

function attempt() {
  return new Promise((resolve) => {
    const sock = net.connect(PORT, HOST)
    let buf = ''
    const timer = setTimeout(() => { sock.destroy(); resolve(false) }, 1500)
    sock.on('connect', () => sock.write(req + '\n'))
    sock.on('data', (d) => {
      buf += d.toString('utf8')
      if (buf.includes('\n')) {
        clearTimeout(timer)
        try {
          const msg = JSON.parse(buf.split('\n')[0])
          sock.destroy()
          resolve(!!msg.result)
        } catch { resolve(false) }
      }
    })
    sock.on('error', () => { clearTimeout(timer); resolve(false) })
  })
}

const deadline = Date.now() + 60000
while (Date.now() < deadline) {
  if (await attempt()) { console.log('READY'); process.exit(0) }
  await new Promise((r) => setTimeout(r, 1000))
}
console.log('NOT_READY')
process.exit(1)

