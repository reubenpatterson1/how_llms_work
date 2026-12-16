import http from 'node:http'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const SITE_ROOT = path.resolve(HERE, '../')
const REPO_ROOT = path.resolve(HERE, '../../')
const PORT = Number(process.argv[2])

const MOUNTS = process.argv.slice(3).map((arg) => {
  const eq = arg.indexOf('=')
  return { prefix: arg.slice(0, eq), root: path.resolve(REPO_ROOT, arg.slice(eq + 1)) }
})

const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.json': 'application/json',
  '.webm': 'video/webm',
}

function notFound(res) {
  res.writeHead(404, { 'Content-Type': 'text/plain', 'Cache-Control': 'no-store' })
  res.end('Not found')
}

const server = http.createServer((req, res) => {
  let pathname
  try {
    pathname = decodeURIComponent(new URL(req.url, 'http://localhost').pathname)
  } catch {
    return notFound(res)
  }
  let root = SITE_ROOT
  let rel = pathname
  for (const m of MOUNTS) {
    if (pathname.startsWith(m.prefix)) {
      root = m.root
      rel = pathname.slice(m.prefix.length - 1)
      break
    }
  }
  let file = path.resolve(root, '.' + rel)
  if (file !== root && !file.startsWith(root + path.sep)) return notFound(res)
  fs.stat(file, (err, st) => {
    if (!err && st.isDirectory()) file = path.join(file, 'index.html')
    fs.readFile(file, (err2, data) => {
      if (err2) return notFound(res)
      res.writeHead(200, {
        'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream',
        'Cache-Control': 'no-store',
      })
      res.end(data)
    })
  })
})

server.listen(PORT)
