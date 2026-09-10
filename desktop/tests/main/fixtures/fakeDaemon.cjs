// 测试用假 daemon：监听给定端口，仅响应 core.ping，其余方法回 method not found。
// 用于 DaemonManager 的 spawn / 复用 / 探活单测，无需真实 Python 环境。
const net = require('node:net')

const port = Number(process.argv[2])
const server = net.createServer((sock) => {
  let buf = Buffer.alloc(0)
  sock.on('data', (chunk) => {
    buf = Buffer.concat([buf, chunk])
    let nl
    while ((nl = buf.indexOf(0x0a)) !== -1) {
      const line = buf.subarray(0, nl).toString('utf8')
      buf = buf.subarray(nl + 1)
      if (!line) continue
      let msg
      try {
        msg = JSON.parse(line)
      } catch {
        continue
      }
      if (msg.method === 'core.ping') {
        sock.write(
          JSON.stringify({
            jsonrpc: '2.0',
            id: msg.id,
            result: {
              server_version: '0.0.0-fake',
              uptime_ms: 1,
              received_at: new Date().toISOString(),
            },
          }) + '\n'
        )
      } else {
        sock.write(
          JSON.stringify({
            jsonrpc: '2.0',
            id: msg.id,
            error: { code: -32601, message: 'method not found' },
          }) + '\n'
        )
      }
    }
  })
})

server.listen(port, '127.0.0.1', () => {
  console.log('FAKE_DAEMON_LISTENING')
})
