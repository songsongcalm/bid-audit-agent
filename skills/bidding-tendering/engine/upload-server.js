/**
 * BidGuard 本地文件服务
 * - 提供工作台页面
 * - 接收页面上传的文件，保存到 bid_files/ 目录（真实落盘）
 * - 列出已上传文件
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const { exec } = require('child_process');

const PORT = process.env.PORT || 8787;
// 重要：以脚本所在目录为根，禁止硬编码带时间戳的临时路径（否则服务重启/移动后数据目录漂移，文件"一改就没"）
const ROOT = __dirname;
const HTML_FILE = path.join(ROOT, 'bidding-check-workspace.html');
const UPLOAD_DIR = path.join(ROOT, 'bid_files');
const REPORTS_DIR = path.join(ROOT, 'reports'); // 2026-11-04 独立报告目录（原 bid_files/reports，与源文件分离）

if (!fs.existsSync(UPLOAD_DIR)) fs.mkdirSync(UPLOAD_DIR, { recursive: true });
if (!fs.existsSync(REPORTS_DIR)) fs.mkdirSync(REPORTS_DIR, { recursive: true });

// 解析 multipart/form-data（单文件，流式收集后写盘）
function parseMultipart(req, cb) {
  const contentType = req.headers['content-type'] || '';
  const m = contentType.match(/boundary=(.+)$/);
  if (!m) return cb(new Error('no boundary'));
  const boundary = '--' + m[1];
  const chunks = [];
  let size = 0;
  req.on('data', c => { chunks.push(c); size += c.length; if (size > 300 * 1024 * 1024) req.destroy(); });
  req.on('end', () => {
    try {
      const buf = Buffer.concat(chunks);
      const headerEnd = buf.indexOf('\r\n\r\n');
      if (headerEnd === -1) return cb(new Error('bad multipart'));
      const header = buf.slice(0, headerEnd).toString('utf8');
      const fnMatch = header.match(/filename="([^"]*)"/);
      if (!fnMatch) return cb(new Error('no filename'));
      const filename = path.basename(fnMatch[1].replace(/[\\/]/g, '_'));
      const dataStart = headerEnd + 4;
      const boundaryBuf = Buffer.from('\r\n' + boundary);
      const dataEnd = buf.indexOf(boundaryBuf, dataStart);
      const data = dataEnd === -1 ? buf.slice(dataStart) : buf.slice(dataStart, dataEnd);
      cb(null, filename, data);
    } catch (e) { cb(e); }
  });
  req.on('error', e => cb(e));
}

function sendJSON(res, code, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': Buffer.byteLength(body) });
  res.end(body);
}

const server = http.createServer((req, res) => {
  const url = req.url.split('?')[0];

  // CORS：允许 file:// 双击打开的工作台页面跨域访问本地服务（浏览器会拦截无 CORS 头的跨源 fetch）
  // 注：本地服务只监听本机回环地址，Access-Control-Allow-Origin 用 * 无安全风险（仅限本机访问）
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');
  if (req.method === 'OPTIONS') { res.writeHead(204); res.end(); return; }

  // 文件上传
  if (req.method === 'POST' && url === '/api/upload') {
    parseMultipart(req, (err, filename, data) => {
      if (err) return sendJSON(res, 400, { ok: false, error: err.message });
      // 文件名净化：防路径穿越（../../etc/passwd）与特殊字符注入
      const safeName = String(filename || 'upload')
        .replace(/[\/\\]/g, '_').replace(/\.\./g, '_')
        .replace(/[^a-zA-Z0-9._\u4e00-\u9fa5-]/g, '_').slice(0, 200);
      const target = path.join(UPLOAD_DIR, safeName);

      fs.writeFile(target, data, e => {
        if (e) return sendJSON(res, 500, { ok: false, error: e.message });
        console.log('[upload]', filename, data.length, 'bytes ->', target);
        // 上传成功后自动登记到 references.json，使新上传的文件立即成为检查目标
        // （历史 bug：上传只落盘不登记，导致 /api/check 仍读旧 references，用户反复"无法检查"）
        try {
          const refFile = path.join(UPLOAD_DIR, 'references.json');
          let refs = [];
          try { refs = JSON.parse(fs.readFileSync(refFile, 'utf8')) || []; } catch (_) {}
          const now = new Date().toISOString();
          const entry = { path: target, name: filename, size: data.length, modified: now, at: now };
          const idx = refs.findIndex(r => r.path === target);
          if (idx >= 0) refs[idx] = entry; else refs.push(entry);
          fs.writeFileSync(refFile, JSON.stringify(refs, null, 2));
        } catch (refErr) { console.log('[upload] references 登记失败(不影响上传):', refErr.message); }
        sendJSON(res, 200, { ok: true, filename, size: data.length, savedPath: target });
      });
    });
    return;
  }

  // 浏览器模式 .doc 等无法本地解析的文件：上传到服务端自动 textutil 转换 + 文本提取
  // 适用：浏览器 File 对象（FileReader 读不到 .doc 二进制），让服务端处理后返回纯文本
  if (req.method === 'POST' && url === '/api/extract-text') {
    const tmpDir = path.join(UPLOAD_DIR, 'tmp');
    if (!fs.existsSync(tmpDir)) fs.mkdirSync(tmpDir, { recursive: true });
    parseMultipart(req, (err, filename, data) => {
      if (err) return sendJSON(res, 400, { ok: false, error: err.message });
      const safeName = filename.replace(/[\\/]/g, '_').slice(0, 200);
      const tmpPath = path.join(tmpDir, Date.now() + '_' + safeName);
      fs.writeFile(tmpPath, data, e => {
        if (e) return sendJSON(res, 500, { ok: false, error: e.message });
        extractFileText(tmpPath, (text, errMsg) => {
          try { fs.unlink(tmpPath, () => {}); } catch (_) {}
          if (errMsg) return sendJSON(res, 200, { ok: false, error: errMsg });
          sendJSON(res, 200, { ok: true, text: text || '', filename });
        });
      });
    });
    return;
  }

  // 外部/服务器部署调用：直接传入招标+投标文本，返回完整检查报告（不依赖文件上传，不存档）
  // 注意：/api/check（无 -text）已预留给前端"服务模式"自动检查（读 references + 存档），此处勿重复定义以免遮蔽
  if (req.method === 'POST' && url === '/api/check-text') {
    let buf = '';
    req.on('data', c => { buf += c; if (buf.length > 50 * 1024 * 1024) req.destroy(); });
    req.on('end', () => {
      try {
        const d = JSON.parse(buf || '{}');
        const rfpText = d.rfpText || '', bidText = d.bidText || '';
        if (!rfpText || !bidText) return sendJSON(res, 400, { ok: false, error: '缺少招标文件或投标文件文本' });
        const refs = [{ name: d.rfpName || '招标文件' }, { name: d.bidName || '投标文件' }];
        const report = analyze(rfpText, bidText, refs);
        sendJSON(res, 200, { ok: true, report });
      } catch (e) { sendJSON(res, 400, { ok: false, error: '请求解析失败：' + e.message }); }
    });
    return;
  }

  // 文件列表
  if (req.method === 'GET' && url === '/api/files') {
    fs.readdir(UPLOAD_DIR, (e, names) => {
      if (e) return sendJSON(res, 500, { ok: false, error: e.message });
      const files = names
        .filter(n => !n.startsWith('.') && n !== 'references.json' && n !== 'reports')
        .map(n => {
          const p = path.join(UPLOAD_DIR, n);
          try { const st = fs.statSync(p); return { name: n, size: st.size, modified: st.mtime, src: 'uploaded' }; } catch (_) { return { name: n }; }
        });
      // 合并引用的本地文件
      let refs = [];
      const refFile = path.join(UPLOAD_DIR, 'references.json');
      try {
        refs = JSON.parse(fs.readFileSync(refFile, 'utf8')) || [];
        refs = refs.filter(r => {
          try { return fs.statSync(r.path).isFile(); } catch (_) { return false; }
        });
      } catch (_) {}
      sendJSON(res, 200, { ok: true, dir: UPLOAD_DIR, files, refs });
    });
    return;
  }

  // 系统文件选择框（macOS NSOpenPanel），返回选中的本地路径
  if (req.method === 'GET' && url === '/api/pick') {
    const script = [
      'set selectedFiles to choose file with prompt "选择招标/投标文件（可多选）" with multiple selections allowed',
      'set output to ""',
      'repeat with f in selectedFiles',
      '  set output to output & (POSIX path of f) & linefeed',
      'end repeat',
      'return output'
    ].join('\n');
    const safeScript = script.replace(/'/g, "'\\''");
    exec(`osascript -e '${safeScript}'`, { timeout: 300000 }, (err, stdout) => {
      if (err) {
        const msg = (err.message || '').toString();
        // 用户取消 (-128)
        if (msg.includes('-128')) {
          sendJSON(res, 200, { ok: true, cancelled: true, paths: [], error: 'cancelled' });
          return;
        }
        // 权限被拒 (-1743 等 TCC 授权错误)
        if (msg.includes('-1743') || msg.includes('未获得授权') || msg.includes('not authorized') || msg.includes('-25211')) {
          console.log('[pick] 权限被拒:', msg);
          sendJSON(res, 200, { ok: true, permissionDenied: true, paths: [], error: 'permission_denied' });
          return;
        }
        // 其他错误
        sendJSON(res, 200, { ok: true, cancelled: true, paths: [], error: msg });
        return;
      }
      const paths = stdout.toString().trim().split('\n').filter(Boolean);
      sendJSON(res, 200, { ok: true, cancelled: false, paths });
    });
    return;
  }

  // 引用本地文件（不复制，仅登记路径）
  if (req.method === 'POST' && url === '/api/reference') {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 1e6) req.destroy(); });
    req.on('end', () => {
      try {
        const { paths } = JSON.parse(body || '{}');
        if (!Array.isArray(paths) || paths.length === 0) return sendJSON(res, 400, { ok: false, error: '请提供文件路径列表' });
        const refFile = path.join(UPLOAD_DIR, 'references.json');
        let refs = [];
        try { refs = JSON.parse(fs.readFileSync(refFile, 'utf8')) || []; } catch (_) {}
        const seen = new Set(refs.map(r => r.path));
        const added = [];
        paths.forEach(p => {
          p = String(p).trim();
          if (!p || seen.has(p)) return;
          try {
            const st = fs.statSync(p);
            if (!st.isFile()) return;
            refs.push({ path: p, name: path.basename(p), size: st.size, modified: st.mtime, at: new Date().toISOString() });
            seen.add(p);
            added.push(path.basename(p));
            console.log('[reference]', p);
          } catch (_) {}
        });
        fs.writeFileSync(refFile, JSON.stringify(refs, null, 2));
        sendJSON(res, 200, { ok: true, added, total: refs.length });
      } catch (err) { sendJSON(res, 400, { ok: false, error: err.message }); }
    });
    return;
  }

  // 删除引用
  if (req.method === 'POST' && url === '/api/unreference') {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 1e6) req.destroy(); });
    req.on('end', () => {
      try {
        const { path: p } = JSON.parse(body || '{}');
        const refFile = path.join(UPLOAD_DIR, 'references.json');
        let refs = [];
        try { refs = JSON.parse(fs.readFileSync(refFile, 'utf8')) || []; } catch (_) {}
        refs = refs.filter(r => r.path !== p);
        fs.writeFileSync(refFile, JSON.stringify(refs, null, 2));
        sendJSON(res, 200, { ok: true });
      } catch (err) { sendJSON(res, 400, { ok: false, error: err.message }); }
    });
    return;
  }

  // 自动识别招标文件：提取项目名称/招标编号/截止时间/限价等（供前端自动回填表单）
  if (req.method === 'POST' && url === '/api/parse-rfp') {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 1e6) req.destroy(); });
    req.on('end', () => {
      try {
        let { path: targetPath } = JSON.parse(body || '{}');
        const refFile = path.join(UPLOAD_DIR, 'references.json');
        let refs = [];
        try { refs = JSON.parse(fs.readFileSync(refFile, 'utf8')) || []; } catch (_) {}
        // 未指定路径时：自动取第一个招标类文件
        if (!targetPath) {
          const rfpRef = refs.find(r => /招标|采购|定稿|rfp|竞谈|磋商/i.test(r.name)) || refs[0];
          if (rfpRef) targetPath = rfpRef.path;
        }
        if (!targetPath || !fs.existsSync(targetPath)) {
          return sendJSON(res, 404, { ok: false, error: '未找到招标文件，请先上传或引用招标文件' });
        }
        extractFileText(targetPath, (text, err) => {
          if (err) return sendJSON(res, 500, { ok: false, error: '文本提取失败: ' + err });
          const info = parseRfpInfo(text, path.basename(targetPath));
          sendJSON(res, 200, { ok: true, file: path.basename(targetPath), info });
        });
      } catch (err) { sendJSON(res, 500, { ok: false, error: err.message }); }
    });
    return;
  }

  // 自动检查：读取引用文件 → 提取文本 → 规则引擎 → 返回报告（并自动存档为历史）
  if (req.method === 'POST' && url === '/api/check') {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 1e6) req.destroy(); });
    req.on('end', () => {
      try {
        const refFile = path.join(UPLOAD_DIR, 'references.json');
        let refs = [];
        try { refs = JSON.parse(fs.readFileSync(refFile, 'utf8')) || []; } catch (_) {}
        if (!refs.length) return sendJSON(res, 400, { ok: false, error: '尚未引用任何文件' });
        // 接收页面传来的项目信息（销售/项目名/编号），用于报告归档
        let meta = {};
        try { meta = JSON.parse(body || '{}'); } catch (_) {}
        runCheck(refs, (report) => {
          // 关联销售与项目信息
          if (meta.projectName) report.project.name = meta.projectName;
          if (meta.sales) report.project.sales = meta.sales;
          report.project.no = meta.no || '';
          // 存档历史报告
          const id = 'r_' + new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14) + '_' + Math.random().toString(36).slice(2, 6);
          report.id = id;
          report.savedAt = new Date().toISOString();
          try {
            fs.writeFileSync(path.join(REPORTS_DIR, id + '.json'), JSON.stringify(report, null, 2));
            console.log('[report saved]', id, '| 销售:', meta.sales || '(未指定)', '|', report.project.name);
          } catch (e) { console.log('[report save fail]', e.message); }
          sendJSON(res, 200, { ok: true, report, reportId: id, saved: true });
        });
      } catch (err) { sendJSON(res, 500, { ok: false, error: err.message }); }
    });
    return;
  }

  // 历史报告列表（按时间倒序，精简摘要）
  if (req.method === 'GET' && url === '/api/reports') {
    let list = [];
    try {
      list = fs.readdirSync(REPORTS_DIR).filter(n => n.endsWith('.json')).map(n => {
        try {
          const r = JSON.parse(fs.readFileSync(path.join(REPORTS_DIR, n), 'utf8'));
          return {
            id: r.id || n.replace('.json', ''),
            savedAt: r.savedAt || r.project?.checkedAt || '',
            project: r.project?.name || '（未识别项目）',
            sales: r.project?.sales || '',
            no: r.project?.no || '',
            rfpFile: r.project?.rfpFile || '',
            bidFile: r.project?.bidFile || '',
            summary: r.summary || { danger: 0, warn: 0, ok: 0 },
            covered: (r.covered || []).length,
          };
        } catch (_) { return null; }
      }).filter(Boolean);
      list.sort((a, b) => new Date(b.savedAt || 0) - new Date(a.savedAt || 0));
    } catch (e) { return sendJSON(res, 500, { ok: false, error: e.message }); }
    sendJSON(res, 200, { ok: true, total: list.length, reports: list });
    return;
  }

  // 历史报告详情（?id=xxx）
  if (req.method === 'GET' && url === '/api/report') {
    const id = (req.url.split('id=')[1] || '').split('&')[0];
    const file = path.join(REPORTS_DIR, id + '.json');
    try {
      const r = JSON.parse(fs.readFileSync(file, 'utf8'));
      sendJSON(res, 200, { ok: true, report: r });
    } catch (e) {
      sendJSON(res, 404, { ok: false, error: '未找到该历史报告: ' + id });
    }
    return;
  }

  // 删除历史报告（?id=xxx）
  if (req.method === 'POST' && url === '/api/report/delete') {
    let body = '';
    req.on('data', c => { body += c; if (body.length > 1e6) req.destroy(); });
    req.on('end', () => {
      try {
        const { id } = JSON.parse(body || '{}');
        if (!id) return sendJSON(res, 400, { ok: false, error: '缺少报告 id' });
        const file = path.join(REPORTS_DIR, id + '.json');
        if (!fs.existsSync(file)) return sendJSON(res, 404, { ok: false, error: '报告不存在' });
        fs.unlinkSync(file);
        sendJSON(res, 200, { ok: true, deleted: id });
      } catch (err) { sendJSON(res, 400, { ok: false, error: err.message }); }
    });
    return;
  }

  // 静态页面
  if (req.method === 'GET' && (url === '/' || url === '/index.html')) {
    fs.readFile(HTML_FILE, (e, data) => {
      if (e) return sendJSON(res, 500, { ok: false, error: e.message });
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8' });
      res.end(data);
    });
    return;
  }

  sendJSON(res, 404, { ok: false, error: 'not found' });
});

// ============================================================
// 自动检查引擎（规则驱动）
// ============================================================
// 提取脚本依赖 pypdf（装在项目 venv 中）；用 venv 的 python 而非裸 managed python，否则 PDF 提取失败
const PYTHON = process.env.BIDGUARD_PYTHON || 'python3';
const EXTRACT_SCRIPT = path.join(ROOT, 'extract_text.py');

function extractFileText(filePath, cb) {
  exec(`"${PYTHON}" "${EXTRACT_SCRIPT}" "${filePath.replace(/"/g, '\\"')}" 300000`, { timeout: 120000, maxBuffer: 10 * 1024 * 1024 }, (err, stdout) => {
    if (err) return cb('', err.message);
    try {
      const d = JSON.parse(stdout);
      cb(d.ok ? (d.text || '') : '', d.error || '');
    } catch (e) { cb('', '解析失败'); }
  });
}

// 从招标文件文本中识别项目元信息（项目名称/招标编号/截止时间/限价/招标人）
function parseRfpInfo(text, filename) {
  const info = { projectName: '', no: '', deadline: '', deadlineTs: '', budget: '', purchaser: '', fromFile: filename || '' };
  if (!text) return info;
  const t = text.replace(/\r/g, '');
  const find = (patterns) => {
    for (const p of patterns) {
      const m = t.match(p);
      if (m && m[1] && m[1].trim()) return m[1].trim();
    }
    return '';
  };

  // 项目名称：优先「项目名称：」，其次标题行，最后文件名清洗
  info.projectName = find([
    /项目名称[：:]\s*([^\n\r]{4,80})/,
    /招标项目名称[：:]\s*([^\n\r]{4,80})/,
    /项目编号[：:]\s*([^\n\r]{4,80})/,
  ]);
  if (!info.projectName) {
    const firstLines = t.split('\n').map(s => s.trim()).filter(Boolean).slice(0, 6);
    const titleHit = firstLines.find(l => /(建设项目|项目|工程|服务|采购)[：: ]?$/.test(l) && l.length >= 8 && l.length <= 60);
    if (titleHit) info.projectName = titleHit.replace(/^第[一二三四五六七八九十\d]+章[\s:：]*/, '');
  }
  if (!info.projectName) {
    // 文件名清洗：去扩展名、去「-定稿」「招标文件」「_」等
    const base = (filename || '').replace(/\.(docx?|pdf|txt|md)$/i, '');
    info.projectName = base
      .replace(/([-_—–]\s*)?(定稿|终稿|发布稿|V\d+|v\d+(\.\d+)?|最终版|盖章版|招标文件|采购文件|招标公告|采购公告|竞谈文件|磋商文件|招标|公告)\s*$/g, '')
      .replace(/[-_—–]+$/, '')
      .trim();
  }
  info.projectName = info.projectName.slice(0, 80);

  // 招标编号
  info.no = find([
    /(?:招标|采购|项目|招标项目|采购项目)编号[：:]\s*([A-Za-z0-9][A-Za-z0-9\-—–_/（）()（）]{3,60})/,
    /编号[：:]\s*(?:第\s*)?([A-Za-z0-9][A-Za-z0-9\-—–_/]{3,60})/,
  ]);

  // 投标截止时间（转成 datetime-local 可用的格式）
  const deadlineRaw = find([
    /投标[和与]?投标?截止(?:日期|时间)[、，]?(?:时间)?[：:]\s*([0-9]{4}\s*年\s*[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日[^，。;\n]{0,15})/,
    /(?:递交|提交|响应文件递交)(?:投标)?(?:截止)?(?:时间|日期)[：:时间]*\s*([0-9]{4}\s*年\s*[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日[^，。;\n]{0,15})/,
    /(?:截止时间|开标时间)[：:时间]*\s*([0-9]{4}\s*年\s*[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日[^，。;\n]{0,15})/,
    /截止(?:日期|时间)[、，]?(?:时间)?[：:]\s*([0-9]{4}\s*年\s*[0-9]{1,2}\s*月\s*[0-9]{1,2}\s*日[^，。;\n]{0,15})/,
  ]);
  if (deadlineRaw) {
    // 注：字符用 \u 转义（点=\u70b9、全角括号=\uFF08/\uFF09），防止全角字符在传输中丢失
    const dm = deadlineRaw.replace(/\s/g, '').match(/(\d{4})年(\d{1,2})月(\d{1,2})日\s*(?:[\uFF08(]?)(\d{1,2})[\u70b9:：时](\d{1,2})?/);
    if (dm) {
      const hh = dm[4] ? dm[4].padStart(2, '0') : '09';
      const mm = dm[5] ? dm[5].padStart(2, '0') : '00';
      info.deadline = `${dm[1]}-${dm[2].padStart(2, '0')}-${dm[3].padStart(2, '0')}T${hh}:${mm}`;
      info.deadlineTs = Date.parse(info.deadline) || 0;
    } else {
      const dm2 = deadlineRaw.replace(/\s/g, '').match(/(\d{4})年(\d{1,2})月(\d{1,2})日/);
      if (dm2) { info.deadline = `${dm2[1]}-${dm2[2].padStart(2, '0')}-${dm2[3].padStart(2, '0')}T09:00`; info.deadlineTs = Date.parse(info.deadline) || 0; }
    }
  }

  // 最高限价/预算（单位：万元/元）
  const budgetRaw = find([
    /最高限价[：:]\s*([0-9,，.]+(?:\s*万元|\s*万|\s*元)?)/,
    /预算金额[：:]\s*([0-9,，.]+(?:\s*万元|\s*万|\s*元)?)/,
    /采购预算[：:]\s*([0-9,，.]+(?:\s*万元|\s*万|\s*元)?)/,
    /项目预算[：:]\s*([0-9,，.]+(?:\s*万元|\s*万|\s*元)?)/,
    /(?:人民币)?[0-9,，.]+(?:\s*万元|\s*万)\s*[（(]?(?:含|不含)税?[）)]?\s*(?:最高限价|预算)/,
  ]);
  if (budgetRaw) {
    const bm = budgetRaw.replace(/,/g, '').replace(/，/g, '').match(/(\d+(?:\.\d+)?)\s*(万元|万|元)/);
    if (bm) info.budget = bm[2] === '元' ? (parseFloat(bm[1]) / 10000).toFixed(2) : bm[1];
  }

  // 招标人/采购人
  info.purchaser = find([
    /(?:招标人|采购人|招标单位|采购单位|招标代理机构)[：:]\s*([^\n\r]{2,40})/,
  ]);

  return info;
}

// 规则引擎：输入招标文本+投标文本，输出结构化报告
function runCheck(refs, done) {
  // 招标/投标文件识别：响应文件常含「采购项目」字样，必须排除投标类文件后再匹配招标特征词
  const isRfpName = (n) => /招标|采购|磋商|竞谈|售卖版|定稿|公告|rfp/i.test(n || '') && !/投标|响应|标书|bid/i.test(n || '');
  const isBidName = (n) => /投标|响应|标书|bid/i.test(n || '');
  // 自动选取「最近引用/上传」的一组：避免 references 里堆了多个项目时，检查永远命中第一个（旧北京银行）
  const pickByRecency = (pred) => {
    const cands = refs.filter(r => pred(r.name));
    if (!cands.length) return null;
    cands.sort((a, b) => new Date(b.at || b.modified || 0) - new Date(a.at || a.modified || 0));
    return cands[0];
  };
  const rfpRef = pickByRecency(isRfpName) || refs[0] || null;
  const bidRef = pickByRecency(isBidName) || (refs[1] || null);
  // 仅抽取实际要用的一组（去重），其余文件不浪费抽取时间
  const selected = [];
  const seenPaths = new Set();
  for (const r of [rfpRef, bidRef]) { if (r && r.path && !seenPaths.has(r.path)) { seenPaths.add(r.path); selected.push(r); } }

  const extractAll = (items, i, cb) => {
    if (i >= items.length) return cb({});
    extractFileText(items[i].path, (text, err) => {
      items[i].text = text; items[i].err = err;
      extractAll(items, i + 1, cb);
    });
  };

  extractAll(selected.slice(), 0, () => {
    const rfpText = rfpRef ? (rfpRef.text || '') : '';
    const bidText = bidRef ? (bidRef.text || '') : '';
    const report = analyze(rfpText, bidText, selected);
    done(report);
  });
}

// 从招标文本解析评分标准：评分项 + 细分要求点（与前端 bgLocal.extractCriteria 一致）
// 支持：① 表格行 `| XX方案 | N分 | 评分标准 |` ② 段落格式 `XX方案（N分）：xxx` ③ 紧凑格式 `XX方案（10分）`
function extractCriteria(rfpText) {
  const rfp = rfpText || '';
  const out = [];
  const idx = rfp.search(/评标办法|评分标准|评审标准|评分细则|评审因素|详细评审|评标细则|评分办法|综合评分法|评审办法/);
  if (idx === -1) return out;
  const sec = rfp.slice(idx, Math.min(rfp.length, idx + 50000));
  const lines = sec.split(/\r?\n/).map(l => l.replace(/\u00A0/g, ' ').replace(/\s+$/, ''));

  // ============ 洋桥模式：纵向三行表 `| 名称` / `| 分值(裸数字)` / `| 标准`（分值为裸数字，分组标题另起行）============
  // 适用：docx 表格被拍平为「每格一行、以 | 开头」的招标文件，例如洋桥数据中心。检测：评分段内出现 >=3 行 `| 数字`。
  {
    const bareScoreRe = /^\s*[|｜]\s*(\d{1,3})\s*$/;
    const isCell = (s) => /^\s*[|｜]\s*\S/.test(s);
    const cellText = (s) => s.replace(/^\s*[|｜]\s*/, '').replace(/\s+$/, '');
    const groupKwRe = /^(商务|技术|价格|报价|资信|信誉|综合|服务)\s*(部分|分)?\s*$/;
    let bareCount = 0;
    for (const l of lines) if (bareScoreRe.test(l)) bareCount++;
    if (bareCount >= 3) {
      const outYQ = [];
      const seenYQ = new Set();
      let curGroup = { name: '', total: 0 };
      let i = 0;
      while (i < lines.length) {
        const line = lines[i];
        const t = line.replace(/\s+$/, '');
        const ct = cellText(line);
        if (!t.trim()) { i++; continue; }
        const gk = t.match(groupKwRe);
        if (gk && !isCell(line)) {
          let total = 0;
          let j = i + 1;
          while (j < lines.length && !isCell(lines[j])) {
            const nt = lines[j].replace(/\s+$/, '').trim();
            if (/^(部分|分)$/.test(nt)) { j++; continue; }
            const mt = nt.match(/^(\d{1,3})\s*分$/);
            if (mt) { total = +mt[1]; j++; continue; }
            if (groupKwRe.test(nt)) break;
            break;
          }
          curGroup = { name: gk[1] + (gk[2] || '部分'), total };
          i = j;
          continue;
        }
        if (isCell(line)) {
          let name = ct;
          // 名称后紧跟的裸 `（N分）` 行（个别项把分值写在名称下一行，如「服务团队（10分）」）需跳过
          if (i + 1 < lines.length) {
            const nn = lines[i + 1].replace(/\s+$/, '').trim();
            if (/^[（(]\s*\d{1,3}\s*分\s*[）)]\s*$/.test(nn)) { i++; }
          }
          let score = 0;
          if (i + 1 < lines.length && bareScoreRe.test(lines[i + 1])) {
            score = +lines[i + 1].match(bareScoreRe)[1];
            i += 2;
          } else { i++; continue; }
          // 标准：当前 `| 文本` 行 + 后续非 `|` 非分组的纯文本行
          let stdLines = [];
          if (i < lines.length && isCell(lines[i])) { stdLines.push(cellText(lines[i])); i++; }
          while (i < lines.length) {
            const sl = lines[i].replace(/\s+$/, '').trim();
            if (!sl) { i++; continue; }
            if (isCell(lines[i])) break;
            if (groupKwRe.test(sl)) break;
            // 末项之后常紧跟评标委员会/废标/中标等正文章节，需在此截断，避免标准串入正文
            if (/^(评标委员会|否决|废标|中标候选人|中标通知书|保密|纪律|监督|投诉|（一）|（二）|（三）|（四）|（五）|第[一二三四五六七八九十百]+章|本项目的|本项目投标人)/.test(sl)) break;
            stdLines.push(sl);
            i++;
          }
          const detail = stdLines.join(' ').replace(/\s+/g, ' ').trim();
          const max = score;
          if (max < 1 || max > 100) continue;
          if (name.length < 2 || name.length > 20) continue;
          if (/^(评分指标|分值|评分标准)$/.test(name)) continue;
          name = name.replace(/\s*\d{1,3}分$/, '');
          const key = name + '|' + max;
          if (seenYQ.has(key)) continue;
          seenYQ.add(key);
          const points = extractPoints(detail);
          outYQ.push({ name, max, detail: detail.slice(0, 200), points, group: curGroup });
          continue;
        }
        i++;
      }
      if (outYQ.length > 0) return outYQ;
    }
  }

  // ============ PDF 拍平模式（北京银行型）：分组/评分项名称可拆多行、分值独立行或拆行 ============
  // 适用：PDF 表格按行拍平，分组标题拆行（`价格部`/`分`/`（50分）`）、名称拆行（`服务承诺及培`/`训方案`）、
  //       分值拆行（`综合实力（5`/`分）`）、偶发「分值+名称同行」（`（17分） 类似项目业绩`）。
  // 检测：拆行分组（X部+分+（N分））或 未闭合分值行 或 分值名称同行，且 standalone （N分）行 >= 3。
  {
    const standalonePtsRe = /^[（(]\s*(\d{1,3})\s*分\s*[）)]\s*$/;
    const tailPtsRe = /^(.{2,20})[（(]\s*(\d{1,3})\s*分\s*[）)]\s*$/;
    const unclosedRe = /[（(]\s*\d{1,3}$/;
    const leadCloseRe = /^分）\s*$/;
    const ptsNameSameLineRe = /^[（(]\s*(\d{1,3})\s*分\s*[）)]\s+(.{2,20})$/;
    const groupPieceRe = /^(商务|技术|价格|报价|资信|信誉|综合|服务)部$/;
    const groupKwRe = /^(商务|技术|价格|报价|资信|信誉|综合|服务)(部分|分)?$/;
    let hasPdfFlat = false, standaloneCount = 0;
    for (let i = 0; i < lines.length; i++) {
      const t = lines[i].trim();
      if (standalonePtsRe.test(t) || tailPtsRe.test(t)) standaloneCount++;
      if (groupPieceRe.test(t) && lines[i + 1] && lines[i + 1].trim() === '分' && lines[i + 2] && (standalonePtsRe.test(lines[i + 2].trim()) || ptsNameSameLineRe.test(lines[i + 2].trim()))) hasPdfFlat = true;
      if (unclosedRe.test(t) && lines[i + 1] && leadCloseRe.test(lines[i + 1].trim())) hasPdfFlat = true;
      if (ptsNameSameLineRe.test(t)) hasPdfFlat = true;
    }
    if (hasPdfFlat && standaloneCount >= 3) {
      // 预处理 1：拆行  `（17分） 类似项目业绩` → `（17分）` + `类似项目业绩`
      const pre = [];
      for (let i = 0; i < lines.length; i++) {
        const t = lines[i].trim();
        const m = t.match(ptsNameSameLineRe);
        if (m) { pre.push('（' + m[1] + '分）', m[2]); } else pre.push(lines[i]);
      }
      // 预处理 2：合并未闭合分值  `综合实力（5` + `分）` → `综合实力（5分）`
      const merged = [];
      for (let i = 0; i < pre.length; i++) {
        if (i + 1 < pre.length && unclosedRe.test(pre[i].trim()) && leadCloseRe.test(pre[i + 1].trim())) {
          merged.push(pre[i].trim() + pre[i + 1].trim());
          i++;
        } else merged.push(pre[i]);
      }
      const prevNE = (arr, line) => { let j = line; while (j >= 0 && !arr[j].trim()) j--; return j; };
      const anchors = [];
      merged.forEach((l, i) => {
        let m = l.match(standalonePtsRe);
        if (m) { anchors.push({ line: i, N: +m[1], tail: false, name: '' }); return; }
        m = l.match(tailPtsRe);
        if (m) { anchors.push({ line: i, N: +m[2], tail: true, name: m[1].trim() }); }
      });
      const infos = anchors.map((a) => {
        if (a.tail) return { a, isGroup: false, name: a.name, nameStart: a.line };
        const li = prevNE(merged, a.line - 1);
        if (li >= 0 && merged[li].trim() === '分') {
          const li2 = prevNE(merged, li - 1);
          if (li2 >= 0 && groupPieceRe.test(merged[li2].trim())) {
            return { a, isGroup: true, groupName: merged[li2].trim().replace(/部$/, '部分'), groupTotal: a.N, nameStart: li2 };
          }
        }
        // 向上合并短行名称（最多 4 行）
        const nameLines = [];
        let j = li;
        while (j >= 0 && nameLines.length < 4) {
          const t = merged[j].trim();
          if (!t) break;
          if (standalonePtsRe.test(t) || tailPtsRe.test(t)) break;
          if (groupKwRe.test(t)) break;
          if (nameLines.length > 0 && /[。；;：:]/.test(t)) break;
          if (t.length > 16 && nameLines.length === 0) break;
          nameLines.unshift(t);
          j = prevNE(merged, j - 1);
        }
        return { a, isGroup: false, name: nameLines.join(''), nameStart: j + 1 };
      });
      const groupsPdf = infos.filter(x => x.isGroup).map(x => ({ line: x.a.line, name: x.groupName, total: x.groupTotal }));
      // 组容量溢出修正：先归"之前最近组"，溢出则归下一组（PDF 错位项如「综合实力」物理上在组行之前）
      const used = new Map();
      groupsPdf.forEach((g, gi) => used.set(gi, 0));
      const outPdf = [];
      const seenPdf = new Set();
      for (let k = 0; k < infos.length; k++) {
        const info = infos[k];
        if (info.isGroup) continue;
        const a = info.a, name = info.name;
        if (name.length < 2 || name.length > 20) continue;
        let gIdx = -1;
        for (let gi = 0; gi < groupsPdf.length; gi++) if (groupsPdf[gi].line <= a.line) gIdx = gi; else break;
        if (gIdx >= 0) {
          const cur = used.get(gIdx) + a.N;
          if (groupsPdf[gIdx].total > 0 && cur > groupsPdf[gIdx].total && gIdx + 1 < groupsPdf.length) gIdx = gIdx + 1;
          used.set(gIdx, used.get(gIdx) + a.N);
        }
        let endLine;
        if (k + 1 < infos.length) endLine = infos[k + 1].nameStart;
        else endLine = merged.length;
        // detail 截断：下一章/页码标记不入 detail
        const seg = [];
        for (let i2 = a.line + 1; i2 < endLine; i2++) {
          const sl = merged[i2].trim();
          if (!sl) continue;
          if (/^第[一二三四五六七八九十]+[章节部分]|^===PAGE|^附\s*[件录]/.test(sl)) break;
          seg.push(sl);
        }
        const detail = seg.join(' ').replace(/\s+/g, ' ').trim();
        const key = name + '|' + a.N;
        if (seenPdf.has(key)) continue;
        seenPdf.add(key);
        const points = extractPoints(detail.slice(0, 600));
        outPdf.push({ name, max: a.N, detail: detail.slice(0, 200), points, group: gIdx >= 0 ? groupsPdf[gIdx] : { name: '', total: 0 } });
      }
      if (outPdf.length > 0) return outPdf;
    }
  }

  // ============ 新模式：段落线性化格式（名称独立行 + （N分）独立行 + 描述 + 尾部数值）============
  // 适用：docx 表格被拍平为段落的招标文件，例如中邮保险「（二）商务、技术（服务）、价格评分标准」
  {
    const groupInlineRe = /^(商务|技术|价格|报价|资信|信誉|综合|服务)(部分|分)?\s*[（(]\s*(\d{1,3})\s*分\s*[）)]\s*$/;
    const groupLabelRe  = /^(商务|技术|价格|报价|资信|信誉|综合|服务)(部分|分)?\s*$/;
    const ptsStandaloneRe = /^[（(]\s*(\d{1,3})\s*分\s*[）)]\s*$/;
    const ptsPrefixRe     = /^[（(]\s*(\d{1,3})\s*分\s*[）)]\s*(.*)$/;
    const headingStopRe   = /^[一二三四五六七八九十百\d]{1,3}\s*[、．.]\s*.{0,14}$/;

    const groups = [];
    const anchors = [];
    const info = lines.map((line, i) => {
      const o = { i, isEmpty: !line.trim(), isGroup: false, isAnchor: false, N: 0, type: '', inlineDesc: '', groupName: '', groupTotal: 0 };
      if (!o.isEmpty) {
        const gi = line.match(groupInlineRe);
        if (gi) { o.isGroup = true; o.groupName = gi[1] + (gi[2] || '部分'); o.groupTotal = +gi[3]; groups.push({ line: i, name: o.groupName, total: o.groupTotal }); }
        else {
          const ps = line.match(ptsStandaloneRe);
          if (ps) { o.isAnchor = true; o.N = +ps[1]; o.type = 'standalone'; anchors.push({ line: i, N: +ps[1], type: 'standalone', inlineDesc: '' }); }
          else {
            const pp = line.match(ptsPrefixRe);
            if (pp) { o.isAnchor = true; o.N = +pp[1]; o.type = 'prefix'; o.inlineDesc = (pp[2] || '').trim(); anchors.push({ line: i, N: +pp[1], type: 'prefix', inlineDesc: (pp[2] || '').trim() }); }
          }
        }
      }
      return o;
    });

    const isGroupKeyword = (s) => groupLabelRe.test((s || '').trim());
    const isPlausibleLabel = (s) => {
      s = (s || '').trim();
      if (!s) return false;
      if (/^\d{1,3}$/.test(s)) return false;
      if (/^[（(]/.test(s)) return false;
      if (/[。！？；：]/.test(s)) return false;
      const len = s.length;
      if (len < 2 || len > 16) return false;
      const cjk = (s.match(/[\u4e00-\u9fa5]/g) || []).length;
      if (cjk < len * 0.5) return false;
      return true;
    };
    const prevNonEmpty = (line) => { let j = line; while (j >= 0 && info[j].isEmpty) j--; return j; };
    const groupAt = (line) => { let g = { name: '', total: 0 }; for (const gp of groups) { if (gp.line <= line) g = gp; else break; } return g; };

    const seen = new Set();
    for (let k = 0; k < anchors.length; k++) {
      const a = anchors[k];
      const li = prevNonEmpty(a.line - 1);
      if (li < 0) continue;
      const label = lines[li].trim();
      if (isGroupKeyword(label)) { groups.push({ line: a.line, name: label.replace(/\s+/g, ''), total: a.N }); continue; }
      if (!isPlausibleLabel(label)) continue;
      const name = label.replace(/[、，,\s]+$/, '').replace(/^[、，,\s]+/, '');
      const max = a.N;
      if (max < 1 || max > 100) continue;
      if (name.length < 2 || name.length > 16) continue;
      let endLine;
      // 停在「下一个评分项名称行」之前：排除下一个评分项名称 + 其尾部分值，避免描述向后一项泄漏
      if (k + 1 < anchors.length) endLine = prevNonEmpty(anchors[k + 1].line - 1);
      else { endLine = lines.length; for (let j = a.line + 1; j < lines.length; j++) { if (headingStopRe.test(lines[j].trim())) { endLine = j; break; } } }
      let descLines;
      if (a.type === 'prefix') descLines = [a.inlineDesc, ...lines.slice(a.line + 1, endLine)];
      else descLines = lines.slice(a.line + 1, endLine);
      while (descLines.length && /^(\d{1,3})$/.test(descLines[descLines.length - 1].trim())) descLines.pop();
      let detail = descLines.join(' ').replace(/\s+/g, ' ').trim();
      if (detail.length > 600) detail = detail.slice(0, 600);
      const key = name + '|' + max;
      if (seen.has(key)) continue;
      seen.add(key);
      const points = extractPoints(detail);
      out.push({ name, max, detail: detail.slice(0, 200), points, group: groupAt(a.line) });
    }
    if (out.length > 0) return out;
  }

  // ============ 旧模式（兼容）：表格行 `| XX | N分 |` 与 内联 `XX（N分）：xxx` ============
  {
    const tailRe = '(?:方案|服务|措施|承诺|计划|人员|团队|案例|业绩|证书|资质|体系|制度|响应|培训|保障|说明|描述|管理|组织|配置|支持|维护|验收|文档|内容|要求|规划|大纲|能力|部署|实践|流程|建设|制度|架构|负责人|经理|总监|专家|代表|组长|协调员|顾问|工程师|架构师|咨询师)';
    const nameRe = new RegExp('([\\u4e00-\\u9fa5A-Za-z0-9、，, ]{2,16}' + tailRe + ')', 'g');
    const scoreRe = /[（(]?\s*(\d{1,3})\s*分\s*[）)]?/;
    const groups = [];
    const gRe = /(?:^|\n)\s*#{0,6}\s*[（(]?[一二三四五六七八九十0-9]+[、.)）．]\s*([\u4e00-\u9fa5A-Za-z]{2,10}分|[\u4e00-\u9fa5A-Za-z]{1,6}部分|[\u4e00-\u9fa5A-Za-z]{1,6}标)(?:\s*[（(]\s*(\d{1,3})\s*分\s*[）)])?/g;
    let gm;
    while ((gm = gRe.exec(sec)) !== null) {
      const rawName = gm[1].replace(/\s+/g, '');
      if (!/(技术|商务|价格|报价|资信|信誉|综合|总分)/.test(rawName)) continue;
      groups.push({ pos: gm.index, name: rawName, total: parseInt(gm[2] || '0', 10) || 0 });
    }
    const seen = new Set();
    const flines = sec.split(/\r?\n/);
    let lineBase = 0;
    for (let li = 0; li < flines.length; li++) {
      let rawLine = flines[li];
      const lineStart = lineBase;
      lineBase += rawLine.length + 1;
      let line = rawLine.replace(/\u00A0/g, ' ').trim();
      if (!line) continue;
      if (/^[|\-=:\s]+$/.test(line)) continue;
      if (line.length > 800) line = line.slice(0, 800);
      let name = null, max = null, detail = '';
      if (line.includes('|') || line.includes('｜')) {
        const cells = line.split(/[|｜]/).map(s => s.trim()).filter(s => s);
        if (cells.length >= 3) {
          for (let i = 0; i < cells.length - 1; i++) {
            const cellName = cells[i];
            const cellScore = cells[i + 1];
            if (!cellName || !cellScore) continue;
            const nm = cellName.match(new RegExp('^([\\u4e00-\\u9fa5A-Za-z0-9、，, ]{2,16}' + tailRe + ')\s*$'));
            if (!nm) continue;
            const sm = cellScore.match(/^\s*[（(]?\s*(\d{1,3})\s*分\s*[）)]?\s*$/);
            if (!sm) continue;
            name = nm[1].replace(/[、，,\s]+$/, '').replace(/^[\s、，,]+/, '');
            max = parseInt(sm[1], 10);
            detail = cells.slice(i + 2).join('；').replace(/\s+/g, ' ').trim();
            break;
          }
        }
      }
      if (!name) {
        const strict = line.match(new RegExp('^([\\u4e00-\\u9fa5A-Za-z0-9、，, ]{2,16}' + tailRe + ')\s*[（(]\s*(\d{1,3})\s*分\s*[）)]\s*[：:]?\s*(.+)$'));
        if (strict) {
          name = strict[1].replace(/[、，,\s]+$/, '').replace(/^[\s、，,]+/, '');
          max = parseInt(strict[2], 10);
          detail = strict[3];
        } else {
          const loose = line.match(nameRe);
          if (loose) {
            const idx2 = line.indexOf(loose[0]);
            const rest = line.slice(idx2 + loose[0].length);
            const sm = rest.match(scoreRe);
            if (sm) {
              name = loose[0].replace(/[、，,\s]+$/, '').replace(/^[\s、，,]+/, '');
              max = parseInt(sm[1], 10);
              detail = rest.slice(sm.index + sm[0].length).replace(/^[：:、，,\s]+/, '');
            }
          }
        }
      }
      if (!name || !max || max < 1 || max > 100) continue;
    if (name.length < 3 || name.length > 16) continue;
    name = name.replace(/[。.；;,，]+$/, '').replace(/^[\s、，,]+/, '');
    if (/^(商务|技术|价格|报价|资信|信誉|综合)(部分|分)?$/.test(name)) continue; // 分组标题（如"商务部分"）不是评分项
    const key = name + '|' + max;
      if (seen.has(key)) continue;
      seen.add(key);
      let group = { name: '', total: 0 };
      for (const g of groups) { if (g.pos <= lineStart) group = g; else break; }
      const detailClean = (detail || '').slice(0, 280);
      const points = extractPoints(detailClean);
      out.push({ name, max, detail: detailClean.slice(0, 200), points, group });
      if (out.length >= 20) break;
    }
  }

  // ============ 宽松兜底：以上模式全部失败时，扫描任何「评分项名（N分）」行内出现 ============
  // 适用：全新未知格式。不依赖表格/换行/词尾层级，只要文本里出现"名称（分值）"就能识别，尽量让用户少改代码。
  if (out.length === 0) {
    const tailKw = '(?:方案|服务|措施|承诺|计划|人员|团队|案例|业绩|证书|资质|体系|制度|响应|培训|保障|配置|支持|维护|验收|文档|内容|要求|部署|架构|建设|能力|报价|费率|设计|标准|流程|管理|组织|说明|描述|分析|理解|需求|现状|结构|运维|安全|等级|水平|指标|证明|评价|情况|配备|简历|职责|分工|规范|机制|策略|目标|原则|概述|简介|介绍|控制|维保|建议|架构师|负责人|经理|总监|组长|代表|顾问|工程师|评分项)';
    const looseRe = new RegExp('([\\u4e00-\\u9fa5A-Za-z0-9、，, ]{2,18}?' + tailKw + ')\\s*[（(]\\s*(\\d{1,3})\\s*分\\s*[）)]', 'g');
    const seenLoose = new Set();
    let lm;
    while ((lm = looseRe.exec(sec)) !== null) {
      const rawName = lm[1].replace(/[、，,\s]+$/, '').replace(/^[\s、，,]+/, '').trim();
      const max = +lm[2];
      if (!rawName || max < 1 || max > 100) continue;
      if (rawName.length < 2 || rawName.length > 18) continue;
      if (/^(商务|技术|价格|报价|资信|信誉|综合|服务)(部分|分)?$/.test(rawName)) continue;
      const key = rawName + '|' + max;
      if (seenLoose.has(key)) continue;
      seenLoose.add(key);
      // 描述：该行剩余内容（限 200 字）
      const lineRest = sec.slice(lm.index + lm[0].length, lm.index + lm[0].length + 200).split(/\r?\n/)[0].trim();
      const detail = (lineRest || rawName).slice(0, 200);
      out.push({ name: rawName, max, detail, points: extractPoints(detail), group: { name: '', total: 0 } });
      if (out.length >= 25) break;
    }
    if (out.length > 0) return out;
  }
  return out;
}

function extractPoints(detail) {
  const nounRe = /(方案|服务|措施|承诺|计划|人员|团队|案例|业绩|证书|资质|体系|制度|响应|培训|保障|说明|描述|管理|组织|配置|支持|维护|验收|文档|内容|要求|平台|能力|设备|系统|架构|流程|机制|工具|材料|报告|清单|数据|功能|性能|安全|审计|演练|维保|备件|升级|巡检|驻场|接口|规范|标准|记录|台账|预案|职责|岗位|名单|拓扑|设计|产品|软件|硬件|服务器|网络|存储|备份|容灾|监测|告警|处置|评估|整改|指标|偏离|证明|负责人|经理|总监|组长|代表|顾问|ISO|CCRC|CSRC|CS|CISP|CISSP|PMP|ITSS|CMMI|27001|20000|27701|9000|14001|45001)/i;
  const removePrefix = (s) => s
    .replace(/^针对[\s\S]{0,12}?(给出|提供|进行)/, '')
    .replace(/^(投标人|供应商|应|须|需|要|必须|应当)?(提供|给出)/, '')
    .replace(/^(需要|要求|包括|包含)/, '')
    .replace(/^(投标人|供应商)?(应|须|需|要|必须|应当)/, '')
    .replace(/^对(?=[一-龥])/, '');
  const removeSuffix = (s) => s
    .replace(/(等方面|方面)?(给出|进行)?(评分|说明|描述|阐述|叙述|叙述说明|详细说明|详细描述)(?![\u4e00-\u9fa5])/, '')
    .replace(/(等方面)(?![\u4e00-\u9fa5])/, '')
    .replace(/(等)(?![\u4e00-\u9fa5])$/, '');
  const clean = (s) => removePrefix(removeSuffix(String(s||'')
      .replace(/\s*\d+\s*分(?![一二三四五六七八九十\d])/g, '') // 剥离子分值"4 分"
      .replace(/^[、，,；;：:\s]+/, '')
      .replace(/[、，,；;：:\s]+$/, '')
      .trim()))
      .replace(/^[\d、，,；;：:\s]+/, '')
      .replace(/\s*\d+\s*分$/, ''); // 尾部"4 分"再清一次
  let txt = clean(detail);
  // 评分公式噪声：得X分 / 满分 / 不计入 / 评委 / 注 / 详见 等，均非「要求点」
  const scoreNoise = /(得\s*\d+(\.\d+)?\s*分|最高得|每[一二三四五六七八九十两\d]*\s*[个项份人名种类套台次位天月年]*\s*得|得$|扣|不计入|满分|评分|打分|评委|此项|详见|注[：:]|说明[：:]|以下|及以上|及以上的|（\d+）|^\d+[、．.、])/;
  const parts = txt.split(/[、，,；;。\n]+/);
  const pts = [];
  for (let p of parts) {
    p = p.trim().replace(/^[（(]?\d+[）)．.、]?\s*/, ''); // 去子编号（1. /（1）/ ①），先 trim 避免 `； ` 分隔留下的前导空格阻断
    p = clean(p);
    if (p.length < 3 || p.length > 24 || pts.includes(p)) continue;
    if (scoreNoise.test(p)) continue;
    if (/^[。？！；：]/.test(p)) continue;
    const hasNoun = nounRe.test(p);
    const hasQty = /[一二三四五六七八九十两\d]\s*(个|项|份|人|名|家|年|种|类|套|台|次|位|天|月)/.test(p);
    if (/^(充分|深入|详细|全面|具体|重点|认真|完整|合理|科学|有效|持续|及时|定期|进一步|同时|结合|围绕|针对)/.test(p) && /(展示|分析|说明|描述|阐述|讲解|论述|介绍|理解|把握|阐述)/.test(p)) continue;
    if (!hasNoun && !hasQty) continue;
    if (!hasNoun && /(展示|分析|说明|描述|阐述|讲解|阐述|论述)/.test(p)) continue;
    pts.push(p);
  }
  return pts.slice(0, 12);
}

// 把要求点拆成核心词（去标点/虚词，2-5 字滑窗）
function splitToCoreTerms(req) {
  let t = String(req || '');
  t = t.replace(/[、，,。；;：:\s的和对与和或等给在]/g, '');
  const terms = new Set();
  const maxLen = Math.min(5, t.length);
  for (let len = maxLen; len >= 2; len--) {
    for (let i = 0; i + len <= t.length; i++) terms.add(t.substr(i, len));
  }
  return Array.from(terms).sort((a, b) => b.length - a.length);
}

// 中文数字 → 阿拉伯数字
function cnToNum(s) {
  s = String(s || '').trim();
  if (/^\d+$/.test(s)) return parseInt(s, 10);
  const map = { '零':0,'一':1,'二':2,'两':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9 };
  if (s === '十') return 10;
  if (s.startsWith('十')) return 10 + (map[s[1]] || 0);
  if (s.endsWith('十')) return (map[s[0]] || 0) * 10;
  let n = 0;
  for (const c of s) n += map[c] || 0;
  return n || null;
}

// 解析要求点数量约束："12家股份制银行的2个案例" → 取最后一个"2个" → {min:2, unit:'个'}
function extractQuantity(req) {
  const s = String(req || '');
  const re = /(?:不少于|至少|不低于|超过|大于等于)?\s*(近)?\s*([一二三四五六七八九十百两\d]+)\s*(个|项|份|人|名|家|年|天|月|种|类|套|台|次|位)/g;
  const found = [];
  let m;
  while ((m = re.exec(s))) {
    const n = cnToNum(m[2]);
    if (n === null || n === 0) continue;
    found.push({ num: n, unit: m[3], raw: m[0].replace(/\s+/g, '') });
  }
  if (!found.length) return null;
  const last = found[found.length - 1];
  return { min: last.num, unit: last.unit, raw: last.raw };
}

// 数量名词等价表（投标用语可能不同："案例"≈"项目/业绩/合同"）
const QTY_EQUIV = {
  '案例': '案例项目业绩合同客户',
  '项目': '案例项目业绩合同客户',
  '业绩': '案例项目业绩合同客户',
  '合同': '案例项目业绩合同客户',
  '客户': '案例项目业绩合同客户',
  '人员': '人员工程师专家成员团队',
  '团队': '人员工程师专家成员团队',
  '证书': '证书认证资质资格',
  '认证': '证书认证资质资格',
  '设备': '设备服务器产品硬件',
  '服务器': '设备服务器产品硬件',
  '产品': '设备服务器产品硬件',
  '方案': '方案设计',
  '服务': '服务支持保障',
};

// 投标文本数量验证：数字+单位 上下文必须含核心名词或等价词
function verifyQuantityInBid(bid, req, q) {
  if (!bid || !q) return { ok: false, kw: '' };
  const cleanReq = String(req).replace(/[一二三四五六七八九十百两\d]+(?:个|项|份|人|名|家|年|种|类|套|台|次|位)/g, '').replace(/近/g, '');
  const terms = (splitToCoreTerms(cleanReq) || []).filter(t => t.length >= 2 && !/\d/.test(t));
  const noun = terms[0] || cleanReq.slice(0, 2);
  const nounKey = Object.keys(QTY_EQUIV).find(k => cleanReq.includes(k)) || noun;
  const equivWords = (QTY_EQUIV[nounKey] || '').match(/.{2}/g) || [];
  const unit = q.unit;
  const numRe = new RegExp('([\\d]+|[一二三四五六七八九十百两]+)\\s*' + unit + '([\\u4e00-\\u9fa5]{0,6})', 'g');
  let m;
  while ((m = numRe.exec(bid))) {
    const n = cnToNum(m[1]);
    if (n === null || n < q.min) continue;
    const after = m[3] || '';
    const ctx = bid.slice(Math.max(0, m.index - 20), m.index + unit.length + 12);
    const ctxClean = ctx.replace(/本项目|我司项目|我项目|本项目名称|本次项目/g, '');
    if (after.includes(nounKey) || ctxClean.includes(nounKey)
        || equivWords.some(w => after.includes(w) || ctxClean.includes(w))
        || terms.some(t => t.length >= 3 && (after.includes(t) || ctxClean.includes(t)))) {
      return { ok: true, kw: m[0].replace(/\s+/g, ''), idx: m.index };
    }
  }
  return { ok: false, kw: '' };
}

// 逐字逐句匹配：核心词命中 + 数量约束验证
// 通用动词/虚词表：匹配时视为「非内容词」，避免"提供/进行/具备"等造成误匹配
const GEN2_REQ = new Set(['提供','给出','进行','具备','具有','拥有','满足','配置','设置','建立','承诺','响应','包括','包含','需要','要求','我们','你们','他们','可以','应该','应当','必须','以及','或者','并且','对于','根据','按照','通过','由于','因此','所以','但是','如果','虽然','予以','加以','使用','采用','确保','保证','实现','完成','开展','落实','加强','完善','出具','提交','加盖','签署','装订','密封','递交','携带','服务','方案','相关','以下','上述','项目','公司','本项','本次','本次项目','针对','围绕','结合']);

function matchRequirement(bidText, req) {
  const bid = String(bidText || '');
  if (!req || req.length < 2) return { found: true, matches: [] };
  if (bid.includes(req)) return { found: true, matches: [{ kw: req, idx: bid.indexOf(req) }] };
  const q = extractQuantity(req);
  if (q && q.unit !== '年') {
    const vq = verifyQuantityInBid(bid, req, q);
    if (vq.ok) return { found: true, matches: [{ kw: vq.kw, idx: vq.idx }] };
  }
  const terms = splitToCoreTerms(req);
  if (!terms.length) return { found: false, matches: [] };
  const hits = terms.map(kw => ({ kw, idx: bid.indexOf(kw) })).filter(h => h.idx >= 0);
  if (!hits.length) return { found: false, matches: [] };
  hits.sort((a, b) => b.kw.length - a.kw.length || a.idx - b.idx);
  const longest = hits[0];
  if (longest.kw.length >= 3 && !GEN2_REQ.has(longest.kw)) return { found: true, matches: [longest] };
  const contentHits = hits.filter(h => h.kw.length >= 2 && !GEN2_REQ.has(h.kw));
  if (contentHits.length >= 1) {
    contentHits.sort((a, b) => a.idx - b.idx);
    return { found: true, matches: [contentHits[0]] };
  }
  return { found: false, matches: [] };
}


// 星号条款行判定：兼容 ★ / ＊ / * 三种字形（国内标书常用半角 *）。
// 排除 7*24 / 7＊24 这类时长写法，避免把服务时限当条款。
function isStarClauseLine(line) {
  const s = String(line || '').trim();
  if (!s) return false;
  if (/[0-9]\s*[★＊*]\s*[0-9]/.test(s)) return false;          // 7*24、7＊24
  if (/^\s*[★＊*]\s*\S/.test(s)) return true;                    // 行首：*需兼容…
  if (/\|\s*[★＊*]\s*\S/.test(s)) return true;                  // 表格单元格：… | *支持…
  return false;
}

// ★ 条款覆盖判定：对条款核心内容做 4~8 字滑窗，命中任一 ≥6 字窗口或多数 2~3 字窗即视为已响应
function starClauseCovered(bid, clause) {
  let c = String(clause || '').replace(/[★＊*\s]/g, '').replace(/（[^）]*）/g, '');
  c = c.replace(/^(投标人|供应商|应答人|卖方|买方|甲方)?\s*(须|应|应当|需|必须|要|须具有|应具备|应提供|需提供|须提供)?\s*(具有|提供|具备|拥有|满足|承诺|配置|设置|建立|出具|提交)?/, '');
  if (c.length < 3) return { ok: false, kw: '' };
  for (let len = Math.min(8, c.length); len >= 4; len--) {
    for (let i = 0; i + len <= c.length; i++) {
      const w = c.substr(i, len);
      if (bid.includes(w)) return { ok: true, kw: w };
    }
  }
  let hit = 0, total = 0;
  for (let len = 3; len >= 2; len--) {
    for (let i = 0; i + len <= c.length; i++) { total++; if (bid.includes(c.substr(i, len))) hit++; }
  }
  if (total && hit / total >= 0.6) return { ok: true, kw: c.substr(0, 6) };
  return { ok: false, kw: '' };
}

// 提取关键词命中上下文（供报告展示"匹配到的投标原文"）
function textSnippet(text, keyword, before, after) {
  if (!text || !keyword) return '';
  before = before || 25; after = after || 80;
  const idx = text.indexOf(keyword);
  if (idx === -1) return '';
  const start = Math.max(0, idx - before);
  const end = Math.min(text.length, idx + keyword.length + after);
  return text.slice(start, end).replace(/\s+/g, ' ').trim();
}

// 从投标文件提取章节结构（与前端 extractBidSections 一致，按层级）
function extractBidSections(text) {
  const secs = [];
  if (!text) return secs;
  const lines = text.split('\n');
  const headingLines = [];
  // 扩展的标题尾缀词：覆盖 评价/符合性/分工/职责/分析/理解/需求/现状/结构/运维/安全/维保 等真实章节名
  const tailKw = '(方案|说明|报告|措施|计划|内容|设计|管理|保障|体系|制度|规范|流程|建议|配置|部署|架构|策略|机制|目标|原则|概述|简介|介绍|评价|符合性|分工|职责|分析|理解|需求|现状|结构|运维|安全|能力|服务|建设|要求|响应|培训|案例|业绩|证书|资质|团队|人员|标准|文档|控制|维保|等级|水平)';
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    let line = raw.replace(/^\s*#{1,6}\s*/, '').trim();
    // 剥离行尾的「（？商务待补充）」「（…）」等注释后缀，再判标题
    line = line.replace(/[（(][^）)]*?[？?][^）)]*?[）)]\s*$/, '').replace(/\s*[（(][^）)]+[）)]\s*$/, '').trim();
    if (!line) continue;
    if (line.length < 2 || line.length > 60) continue;
    if (/[。？！；：]$/.test(line)) continue;   // 句子不以标题结尾
    if (/[，,]/.test(line)) continue;            // 含逗号基本不是标题
    let level = 99;
    let matched = false;
    const hashes = (raw.match(/^\s*(#+)/) || ['',''])[1];
    const mdLevel = hashes.length;
    if (/^第[一二三四五六七八九十0-9]+[章节部分篇条款]\s*[、:]?\s*[^\s]/.test(line)) { level = Math.min(level, 1); matched = true; }
    if (/^[一二三四五六七八九十]+[、]\s*\S/.test(line)) { level = Math.min(level, 2); matched = true; }
    if (/^[（(][一二三四五六七八九十0-9]+[）)]\s*\S/.test(line)) { level = Math.min(level, 3); matched = true; }
    if (/^\d{1,2}(?:\.\d{1,2}){0,3}\s*[\.、．]\s*[^\s]/.test(line)) { level = Math.min(level, 4); matched = true; }
    if (new RegExp('^[A-Za-z一-鿿]{2,40}' + tailKw + '$').test(line)) { level = Math.min(level, 5); matched = true; }
    if (/^【[^】]{2,40}】$/.test(line)) { level = Math.min(level, 2); matched = true; }
    if (/^[A-Z][A-Z0-9\s]{3,40}$/.test(line)) { level = Math.min(level, 3); matched = true; }
    // 通用短名词标题：2-20 字、无句末标点/逗号、非纯数字、多为中文
    if (!matched && /^[一-鿿A-Za-z][一-鿿A-Za-z0-9（）()\-\s]{1,19}$/.test(line) && !/^[0-9]+$/.test(line) && !/[-：:／/]/.test(line)) {
      const cjk = (line.match(/[一-鿿]/g) || []).length;
      if (cjk >= line.length * 0.5) { level = 6; matched = true; }
    }
    if (matched && mdLevel > 0) level = Math.min(level, mdLevel);
    if (matched) headingLines.push({ pos: i, line, raw, level });
  }

  const lineStarts = [0];
  let cumPos = 0;
  for (let k = 0; k < lines.length - 1; k++) {
    cumPos += lines[k].length + 1;
    lineStarts.push(cumPos);
  }

  for (let i = 0; i < headingLines.length; i++) {
    const h = headingLines[i];
    // 若下一个标题与本标题相同且紧邻（重复标题，如"售后服务方案"连续两行），跳过本空壳章节（保留含内容的后者）
    if (i + 1 < headingLines.length && headingLines[i + 1].line === h.line && (lineStarts[headingLines[i + 1].pos] - lineStarts[h.pos]) <= 30) continue;
    const start = lineStarts[h.pos];
    let end;
    for (let j = i + 1; j < headingLines.length; j++) {
      if (headingLines[j].level <= h.level) {
        end = lineStarts[headingLines[j].pos];
        break;
      }
    }
    if (end === undefined) end = text.length;
    secs.push({ title: h.line, start, end, text: text.slice(start, end), level: h.level });
  }
  return secs;
}

// 为评分项找投标文件最相关章节（与前端 findBestSection 一致）
function findBestSection(criterionName, sections, groupName) {
  if (!sections.length || !criterionName) return null;
  const name = criterionName.trim();
  const cleanName = name.replace(/^(第[一二三四五六七八九十0-9]+[章节部分篇条款]\s*)?(\d+(?:\.\d+)*[\.、．\s]*)?\s*/, '').trim();
  const tailRe = /(方案|服务|措施|承诺|计划|说明|描述|报告|内容|要求|管理|保障|体系|制度|配备|建设|提供|具备|情况|标准|响应|培训|案例|业绩|证书|资质|团队|人员|架构|能力|组织|配置|支持|维护|验收|流程|机制|负责人|经理|总监|组长|代表|顾问|工程师)$/;
  const STOP_WORDS = new Set(['方案','服务','措施','承诺','计划','说明','描述','报告','内容','要求','管理','保障','体系','制度','团队','人员','支持','维护','配置','组织','验收','流程','机制','能力','架构','标准','培训','文档','案例','业绩','证书','资质','配备','建设','提供','具备','情况','响应']);
  const coreName = cleanName.replace(tailRe, '').trim();
  // 剥尾后若只剩弱词（<2字 或 纯停用词，如"服务团队"→"服务"），回退用完整名，避免误匹配"服务端要求"等含弱词章节
  const coreNameFinal = (coreName.length < 2 || STOP_WORDS.has(coreName)) ? cleanName : coreName;
  // 2-6 字滑窗（如 "维保费率" 切成 ["维保费率","维保费","保费率","维保","保费","费率"]，"售后与服务团队" 类似）
  const windows = [];
  for (let len = 6; len >= 2; len--) {
    for (let i = 0; i + len <= coreNameFinal.length; i++) {
      windows.push(coreNameFinal.substr(i, len));
    }
  }
  const splitByCharType = (s) => {
    const out = []; let cur = ''; let lastType = '';
    for (const c of s) {
      const t = /[A-Za-z]/.test(c) ? 'A' : (/\d/.test(c) ? 'D' : 'C');
      if (t !== lastType && cur) { out.push(cur); cur = ''; }
      cur += c; lastType = t;
    }
    if (cur) out.push(cur);
    return out;
  };
  const cleanTokens = splitByCharType(cleanName);
  const coreTokens = splitByCharType(coreNameFinal);
  const strongWords = cleanTokens.filter(w => !STOP_WORDS.has(w) && w.length >= 2);

  let best = null, bestScore = -1;
  // 不再限定于带编号的顶层标题：技术标常用无编号短标题（集成方案/产品符合性/售后服务方案），应全部纳入候选
  const candidateSet = sections;
  for (const s of candidateSet) {
    let score = 0;
    const stitle = s.title.trim();
    const secCore = stitle.replace(/^(第[一二三四五六七八九十0-9]+[章节部分篇条款]\s*)?(\d+(?:\.\d+)*[\.、．\s]*)?\s*/, '').replace(tailRe, '').trim();

    let matchedWindows = 0;
    let matchedWeights = 0;
    const seenWin = new Set();
    for (const w of windows) {
      if (seenWin.has(w)) continue;
      if (stitle.includes(w) || secCore.includes(w)) {
        seenWin.add(w);
        matchedWindows++;
        matchedWeights += Math.min(w.length, 6);
      }
    }
    let matchedTokens = 0;
    for (const w of coreTokens) {
      if (stitle.includes(w) || secCore.includes(w)) matchedTokens++;
    }
    let matchedStrong = 0;
    for (const sw of strongWords) {
      if (stitle.includes(sw) || secCore.includes(sw)) matchedStrong++;
    }

    // 硬门槛：至少 1 个 token、滑窗词或强特征词命中标题
    if (matchedWindows === 0 && matchedTokens === 0 && matchedStrong === 0
        && !stitle.includes(cleanName) && !cleanName.includes(secCore) && !secCore.includes(coreNameFinal)) {
      continue;
    }
    if (stitle.includes(cleanName) || cleanName.includes(stitle)) score += 100;
    // T2/T3 要求 secCore 非停用词，避免"服务流程"剥尾成"服务"后与"服务团队"误加分
    else if (coreNameFinal && !STOP_WORDS.has(secCore) && (stitle.includes(coreNameFinal) || coreNameFinal.includes(secCore))) score += 70;
    else if (coreNameFinal && secCore && !STOP_WORDS.has(secCore) && (stitle.includes(secCore) || secCore.includes(coreNameFinal))) score += 50;

    // T4: 滑窗词命中比例评分（按字符长度加权）
    if (windows.length > 0 && matchedWeights > 0) {
      const ratio = matchedWeights / Math.max(1, coreName.length);
      if (ratio >= 0.5) score += 70;
      else if (ratio >= 0.3) score += 45;
      else if (ratio >= 0.15) score += 25;
    }
    if (coreTokens.length > 0 && matchedTokens > 0) {
      const ratio = matchedTokens / coreTokens.length;
      if (ratio >= 0.5) score += 30;
      else if (ratio >= 0.3) score += 20;
      else if (ratio >= 0.15) score += 12;
    }
    if (strongWords.length > 0) {
      const strongRatio = matchedStrong / strongWords.length;
      if (strongRatio >= 0.5) score += 60;
      else if (matchedStrong > 0) score += 35;
    }
    // 惩罚：章节过长可能是"大杂烩"，降权
    if (s.text) {
      if (s.text.length > 10000) score -= 30;
      else if (s.text.length > 5000) score -= 15;
      else if (s.text.length > 2000) score -= 8;
    }
    // 惩罚：章节标题过短 / 核心词极短
    if (stitle.length < 4) score -= 15;
    if (secCore && secCore.length < 2) score -= 10;
    // 轻微偏好更顶层的标题（层级越小越可能是「这一章」而非子章节）
    if (s.level <= 2) score += 10;

    if (score > bestScore) { bestScore = score; best = s; }
  }
  // 组感知守卫：商务/价格 类评分项只应匹配投标文件中同组的章节；
  // 若最佳匹配是技术类章节（如仅因通用词「项目」⊆「项目经理」），则视为不在本投标文件中，返回 null
  if (best && bestScore >= 30) {
    const g = groupName || '';
    if (/商务/.test(g) && !/(商务|资质|财务|案例|业绩|审计|证书|营业执照|信誉|类似|增资|净资产|注册资金|纳税)/.test(best.title)) best = null;
    else if (/价格|报价/.test(g) && !/(报价|价格|维保|限价|费率|金额|优惠|折扣)/.test(best.title)) best = null;
  }
  // 人员类评分项守卫：评分项名含人员特征词（团队/人员/工程师/经理…）时，候选标题必须含同词，
  // 否则视为不在本投标文件中（避免"服务团队"仅靠弱窗"服务"误匹配"服务端要求"）
  if (best && bestScore >= 30) {
    const personKws = ['团队', '人员', '工程师', '经理', '总监', '组长', '负责人', '顾问', '专家'];
    const hitKw = personKws.find(k => cleanName.includes(k));
    if (hitKw && !best.title.includes(hitKw)) best = null;
  }
  return bestScore >= 30 ? best : null;
}

function matchCriteria(bidText, criteria) {
  const bid = bidText || '';
  // 提取章节结构 + 给每个评分项找章节
  const sections = extractBidSections(bid);
  (criteria || []).forEach(c => {
    c.points = (c.points || []).map(p => (typeof p === 'string') ? { req: p, found: false } : p);
    // 第一阶段：先为每个评分项定位章节（findBestSection 只做标题映射，不做边界）
    c._sec = findBestSection(c.name, sections, c.group && c.group.name);
  });
  // 第二阶段：统一划定应答范围 —— [本评分项章节 start, 下一个评分项章节 start)
  // 原因：投标章节词尾/层级混乱（如"项目服务方案及需求理解程度"level6 的子标题"重难点问题和关键问题分析"level5，
  // 又如"服务承诺及培训方案"与子标题"驻场能力培训方案"同前缀不同词），按词尾切分会把父章节截成空壳。
  // 投标文件通常按评分标准顺序组织章节，故"到下一个评分项章节为止"是最稳的应答边界（中邮/洋桥/北京银行统一适用）。
  const secStarts = criteria.map(c => (c._sec ? c._sec.start : -1)).filter(s => s >= 0).sort((a, b) => a - b);
  (criteria || []).forEach(c => {
    const sec = c._sec;
    c.foundTitle = !!sec;
    if (sec) {
      let end = bid.length;
      const nxt = secStarts.find(s => s > sec.start);
      if (nxt !== undefined) end = nxt;
      c.sectionRange = { start: sec.start, end };
      c.titleSnippet = bid.slice(sec.start, Math.min(end, sec.start + 120)).replace(/\s+/g, ' ').trim();
    } else {
      c.titleSnippet = '';
      c.sectionRange = null;
    }
    const searchScope = sec ? bid.slice(sec.start, c.sectionRange.end) : bid;
    (c.points || []).forEach(p => {
      const req = p.req || p;
      const r = matchRequirement(searchScope, req);
      p.found = r.found;
      p.matchKw = r.matches[0] ? r.matches[0].kw : '';
      p.snippet = r.found ? textSnippet(bid, r.matches[0].kw) : '';
      p.qty = extractQuantity(req);
      p.inSection = !!sec;
    });
    c.covered = (c.points || []).length > 0
      ? Math.round((c.points.filter(p => p.found).length / c.points.length) * 100)
      : (c.foundTitle ? 100 : 0);
    delete c._sec;
  });
  return criteria;
}

// 产品维度（与前端 BG_PRODUCTS 一致：万相/CWPP、无相/AI、RASP、微隔离、防勒索、深睿、蜂巢/容器、万象/运营）
const SERVER_PRODUCTS = [
  { key:'wx', name:'万相/CWPP主机', kws:['万相','CWPP','主机安全','HIDS','EDR','主机防护'] },
  { key:'wux', name:'无相/AI', kws:['无相'] },
  { key:'rasp', name:'RASP', kws:['RASP'] },
  { key:'wei', name:'微隔离', kws:['微隔离'] },
  { key:'fang', name:'防勒索', kws:['防勒索','藤云','勒索'] },
  { key:'shen', name:'深睿', kws:['深睿','XDR','THP'] },
  { key:'feng', name:'蜂巢/容器安全', kws:['蜂巢','容器安全','容器'] },
  { key:'wxl', name:'万象/运营', kws:['万象','安全运营','SOAR','态势'] },
];

function detectProducts(rfpText, bidText) {
  const t = (rfpText || '') + '\n' + (bidText || '');
  return SERVER_PRODUCTS.map(p => {
    const count = p.kws.reduce((s,k) => s + (t.split(k).length - 1), 0);
    return { key: p.key, name: p.name, count };
  }).filter(p => p.count > 0).sort((a,b) => b.count - a.count);
}

function analyze(rfp, bid, refs) {
  const report = {
    project: { name: '', rfpFile: '', bidFile: '', checkedAt: new Date().toLocaleString('zh-CN') },
    p0: [], // 废标风险 [{level:'danger'|'warn'|'ok', item, detail}]
    p1: [], // 评分对照
    summary: { danger: 0, warn: 0, ok: 0 },
    covered: [], // 已核对文件
  };

  // 招标/投标文件识别：响应文件常含「采购项目」字样，必须排除投标类文件后再匹配招标特征词
  const isRfpName = (n) => /招标|采购|磋商|竞谈|售卖版|定稿|公告|rfp/i.test(n || '') && !/投标|响应|标书|bid/i.test(n || '');
  const isBidName = (n) => /投标|响应|标书|bid/i.test(n || '');
  const rfpName = (refs.find(r => isRfpName(r.name)) || refs[0] || {});
  const bidName = (refs.find(r => isBidName(r.name)) || refs[1] || {});
  report.project.rfpFile = rfpName.name || '';
  report.project.bidFile = bidName.name || '';

  // —— 项目名称 / 截止 / 限价 ——
  let projName = '';
  // 优先：首页标题行（PDF 提取常跨行，先去空白拼接；"…XX项目"结尾）
  const head = rfp.slice(0, 400).replace(/\s+/g, '');
  const tm = head.match(/([\u4e00-\u9fa5A-Za-z0-9（）()\-—]{8,50}(?:采购|建设|改造|提升|运维|服务|工程)项目)/);
  if (tm) projName = tm[1];
  if (!projName) {
    // 其次：文本前部"项目名称："（限前 3000 字 + 4-80 字，避免命中投标函模板的空字段）
    const nameMatch = rfp.slice(0, 3000).match(/项目名称[：:]\s*([^\n\r]{4,80})/);
    if (nameMatch) projName = nameMatch[1].trim();
  }
  if (!projName) {
    const firstLines = rfp.split('\n').map(s => s.trim()).filter(Boolean).slice(0, 6);
    const titleHit = firstLines.find(l => /(建设项目|项目|工程|服务|采购)[：: ]?$/.test(l) && l.length >= 8 && l.length <= 60);
    if (titleHit) projName = titleHit.replace(/^第[一二三四五六七八九十\d]+章[\s:：]*/, '');
  }
  report.project.name = projName || '（未识别）';
  const pMatch = rfp.match(/(?:招标人|采购人|招标单位|采购单位)[\uFF1A:]\s*([^\n\r]{2,40})/);
  if (pMatch) report.project.purchaser = pMatch[1].trim();
  const dlMatch = rfp.match(/投标截止[^\d]*([0-9]{4}\s*年\s*[0-9]+\s*月\s*[0-9]+\s*日[^\n\r]{0,12})/);
  if (dlMatch) report.p0.push({ level: 'ok', item: '投标截止时间', detail: dlMatch[1].trim() });
  const limitMatch = rfp.match(/最高投标限价[^\d]*([\d.]+)\s*万/) || rfp.match(/预算金额[^\d]*([\d.]+)\s*万/) || rfp.match(/采购预算[^\d]*([\d.]+)\s*万/) || rfp.match(/项目预算[^\d]*([\d.]+)\s*万/);
  if (limitMatch) report.p0.push({ level: 'ok', item: '最高限价', detail: limitMatch[1] + ' 万元' });

  // —— 星号硬性条款清单（招标文件要求提供的） ——
  // ⚠️ 字形兼容（2026-11-04 中央国债实测）：国内标书大量用半角 * 或全角 ＊，只认 ★ 会整块漏检——
  //    该项目技术需求书 ★ 0 处、* 136 行，引擎却报"★0 处"，等于这一项从未检查过。
  const starFiles = [];
  const starLines = rfp.split('\n').filter(isStarClauseLine);
  starLines.forEach(l => {
    const m = l.match(/(?:^|\|)\s*[★＊*]\s*([^\n\r|]{2,80})/);
    if (m && m[1].trim()) starFiles.push(m[1].trim());
  });
  // 检查投标文件是否包含这些关键词
  starFiles.forEach(f => {
    const kw = f.replace(/（[^）]*）/g, '').replace(/[★＊*\s]/g, '');
    if (kw.length < 3) return;
    const sc = starClauseCovered(bid, f);
    if (sc.ok) {
      report.p0.push({ level: 'ok', item: '★ ' + f, detail: '已在投标文件中找到对应内容：『' + textSnippet(bid, sc.kw) + '』' });
    } else {
      report.p0.push({ level: 'danger', item: '★ ' + f, detail: '投标文件中未检索到「' + kw.slice(0, 12) + '」相关内容，缺失可能导致废标' });
    }
  });

  // —— 资质证书检查（仅当招标文件实际要求该资质时才核对，避免对未要求项误报）——
  // ⚠️ 触发词铁律（2026-09-10 国开行项目误报教训）：招标侧只能用【证书专有全称】，禁用泛词——
  //    裸「著作权」→ 被合同知识产权条款「知识产权指…著作权、集成电路布图设计专有权…」触发，
  //               误报"招标要求提供软件著作权证书"（本项目实际从未要求软著，用户当场质疑）；
  //    裸「ISO」→ 被 ISO9001/14001/45001 触发；裸「20000」→ 被金额触发；
  //    「安全运维 / 信息安全服务」→ 任何安全运维类项目的服务描述都会命中。
  //    判据：该词单独出现时，是否已足以证明"招标要求提交此证书"？否则一律下沉为专有全称。
  const certRfpKw = {
    'ISO 27001': ['27001', '信息安全管理体系', 'ISO/IEC 27001', 'ISO 27001', 'ISO27001'],
    'ISO 20000': ['ISO 20000', 'ISO20000', 'ISO/IEC 20000', '信息技术服务管理体系'],
    'ITSS': ['ITSS'],
    'CS 证书': ['信息系统建设和服务能力', 'CS证书', 'CS评估', 'CS2', 'CS3', 'CS4'],
    'CCRC': ['CCRC', '信息安全服务资质', '安全运维服务资质', '安全集成服务资质', '信息安全服务认证'],
    'CISP': ['CISP'],
    'PMP': ['PMP'],
    'CISSP': ['CISSP'],
    '软件著作权': ['软件著作权', '软著'],
    '销售许可证': ['销售许可证', '计算机信息系统安全专用产品'],
  };
  Object.entries(certRfpKw).forEach(([label, rfpKws]) => {
    const rfpMentions = rfpKws.some(k => rfp.includes(k));
    if (!rfpMentions) return;
    const bidKws = (label === 'ISO 27001') ? ['ISO27001', 'ISO 27001', '信息安全管理体系']
      : (label === 'ISO 20000') ? ['ISO20000', 'ISO 20000', '服务管理体系']
      : (label === 'CS 证书') ? ['CS ', '信息系统建设和服务能力', 'CS证书']
      : (label === 'CCRC') ? ['CCRC']
      : (label === '软件著作权') ? ['软件著作权', '软著']
      : [label];
    const hitKw = bidKws.find(k => bid.includes(k));
    report.p0.push(hitKw
      ? { level: 'ok', item: label + ' 证书', detail: '招标文件提及' + label + '，投标文件中已提供：『' + textSnippet(bid, hitKw) + '』' }
      : { level: 'warn', item: label + ' 证书', detail: '招标文件提及' + label + '，投标技术部分未见相关证明——请人工确认是否属强制要求（资质证书一般放在商务标，技术部分不含属正常）' });
  });

  // —— 风险词扫描 ——
  // ⚠️ 语境铁律（2026-09-10 国开行误报教训）：只列【指向投标人自身资格/能力缺陷】的短语。
  //    裸词「未提供 / 无法提供 / 缺失 / 模糊 / 待定 / 无。」全部误报：
  //      ·「如供应商未提供此偏离表，则表示…」= 引用招标条款
  //      ·「外包无法提供服务时，可能导致…」= 应急预案的风险分析（正面文本）
  //      ·「待定」在投标文本里几乎总是「特定」的错字 → 已由文字硬伤库覆盖，勿重复报
  //    故改为第一人称限定短语 + 明确的证书状态短语。
  const riskWords = ['续办中', '正在办理', '正在申办', '暂缺', '暂未取得', '尚未取得',
    '待补充', '待完善', '我方无法提供', '我司无法提供', '本公司无法提供', '暂无相关证明'];
  riskWords.forEach(w => {
    const idx = bid.indexOf(w);
    if (idx > -1) {
      const ctx = bid.slice(Math.max(0, idx - 60), idx + 60).replace(/\n/g, ' ');
      report.p0.push({ level: 'warn', item: '风险表述：' + w, detail: ctx });
    }
  });

  // —— 文字硬伤扫描（2026-09-10 新增：固化自国开行技术标六轮复审经验）——
  // 关键词扫描抓不到的三类裸眼盲区：衍字、同音误用、标点/成对符号错误。逐稿必查。
  const bidLines = bid.split('\n');
  const typos = [];

  // A. 高置信「错字疫苗库」：逐条 grep，几乎无误报。新逮到的错字串应持续追加，只增不删。
  const typoLib = [
    { re:/待定(?=的(?:主机|进程|资产|对象))/, msg:'「待定」应为「特定」（白名单语境是对已可信对象放行）' },
    { re:/析安全设备/, msg:'衍字「析」：「开展析安全设备系统升级」应为「开展安全设备系统升级」' },
    { re:/涉及到/, msg:'冗余助词：「涉及到」应为「涉及」' },
    { re:/作为为/, msg:'虚词重复：「作为为本次项目」应为「作为本次项目」' },
    { re:/着着/, msg:'衍字：「影响着着后续」应为「影响着后续」' },
    { re:/成成果/, msg:'衍字：「编制成成果报告」应为「编制成果报告」' },
    { re:/极其[^重]/, msg:'同音误用：「极其环境」应为「及其环境」' },
    { re:/风险识[^别]/, msg:'同音误用：「识别风险识，」应为「识别风险时，」' },
    { re:/制做成/, msg:'拗口：「制做成」应为「制成」' },
    { re:/执人寿式/, msg:'错字乱码：「执人寿式配置」应为「执行方式配置」' },
    { re:/(?:扫描|查询|运行|执行|设置|响应|服务|处理)时时间/, msg:'衍字「时」：「扫描时时间」应为「扫描时间」' },
    { re:/职能配置/, msg:'同音误用：「予以职能配置」疑应为「予以智能配置」' },
    { re:/(?:，，|。。|、、|；；|：：|！！|？？)/, msg:'双标点（手工改句高频遗漏）' },
    { re:/(?:待补充|待确认|待填写|XXXX|××××|TODO)/, msg:'占位符残留，须填实后再交' },
    { re:/(?:满足|具备|符合|达到|涵盖|包括|适应|覆盖|支持|提供|实现|保证|保障|完成)。[\u4e00-\u9fa5]{2,6}[，,；;]/, msg:'句号错位：句号疑似误插句中（如「应用软件满足。平滑移植」应为「满足平滑移植」）' },
    { re:/[。，、；：][,;]|[,;][。，、；：]/, msg:'标点混排：全角标点与半角逗号/分号相邻（如「相关信息。,至少」）' },
    { re:/(?:帮助|起到|进行|得以|旨在|便于|有利于)[\u4e00-\u9fa5]{0,4}(?:连续性|可靠性|可用性)/, msg:'缺谓语：动宾搭配不完整（如「帮助自身业务连续性」应为「保障自身业务连续性」）' },
  ];
  typoLib.forEach(rule => {
    const re = new RegExp(rule.re.source, 'g');
    let shown = 0;
    bidLines.forEach((line, i) => {
      let m; re.lastIndex = 0;
      while ((m = re.exec(line)) !== null) {
        if (shown < 3) {
          typos.push({ kind: 'high', line: i + 1, hit: m[0], msg: rule.msg, ctx: line.slice(Math.max(0, m.index - 22), m.index + 22) });
          shown++;
        }
        if (m.index === re.lastIndex) re.lastIndex++;
      }
    });
  });

  // B. 疑似衍字：连续同字扫描（词界连字白名单过滤，误报率高，报出后仍需人工确认）
  const DUP_WHITE = new Set(['时时','一一','渐渐','常常','往往','刚刚','仅仅','逐步','层层','点点','种种','件件','次次','纷纷','轻轻','紧紧','牢牢','默默','明明','白白','整整','处处','面面','年年','月月','天天','产产','行行','续续','文文','目目','有有','请请','组组','成成','为为']);
  let dupShown = 0;
  bidLines.forEach((line, i) => {
    const re = /([\u4e00-\u9fa5])\1/g; let m;
    while ((m = re.exec(line)) !== null) {
      if (DUP_WHITE.has(m[0])) continue;
      if (dupShown < 6) {
        typos.push({ kind: 'low', line: i + 1, hit: m[0], msg: '疑似衍字（重复同字）', ctx: line.slice(Math.max(0, m.index - 22), m.index + 22) });
        dupShown++;
      }
    }
  });

  // C. 成对符号配平（改词改句最易留多余右括号/引号）
  // 注意：必须排除文档编号写法「1）」「（1）」「一）」——它们天然不成对，否则全是误报
  const SYM_PAIRS = [['（', '）'], ['【', '】'], ['《', '》'], ['“', '”']];
  let symShown = 0;
  bidLines.forEach((line, i) => {
    SYM_PAIRS.forEach(pair => {
      let ca, cb;
      if (pair[0] === '（') {
        // 先剔除文档编号整体（「（1）」「1）」），再计数——编号天然不成对，不剔除全是误报；
        // 「1）」的判定必须收紧到「行首或句末标点之后」，否则会误伤「（7*24）」「（50元以下）」里的「24）」这类
        let s = line.replace(/（[\d一二三四五六七八九十]+）/g, '');
        s = s.replace(/(^|[；;：:。、\s])[\d一二三四五六七八九十]+）/g, '$1');
        ca = (s.match(/（/g) || []).length;
        cb = (s.match(/）/g) || []).length;
      } else {
        ca = line.split(pair[0]).length - 1;
        cb = line.split(pair[1]).length - 1;
      }
      if (ca !== cb && symShown < 5) {
        typos.push({ kind: 'low', line: i + 1, hit: pair[0] + '/' + pair[1] + ' 计数 ' + ca + ':' + cb, msg: '成对符号疑似不配平', ctx: line.slice(0, 60) });
        symShown++;
      }
    });
  });

  // 汇总：同类型错误合并为一条，避免刷屏
  report.typos = typos;
  report.typoCount = typos.length;
  const byMsg = {};
  typos.filter(t => t.kind === 'high').forEach(t => { (byMsg[t.msg] = byMsg[t.msg] || []).push(t); });
  Object.keys(byMsg).forEach(msg => {
    const arr = byMsg[msg];
    report.p0.push({
      level: 'warn',
      item: '文字硬伤：' + msg.slice(0, 30),
      detail: '命中 ' + arr.length + ' 处 → ' + arr.slice(0, 3).map(t => '第' + t.line + '段「…' + t.ctx + '…」').join('；'),
    });
  });
  const lowTypos = typos.filter(t => t.kind !== 'high');
  if (lowTypos.length) {
    report.p0.push({
      level: 'warn',
      item: '文字硬伤：疑似衍字/符号不配平 ' + lowTypos.length + ' 处（需人工确认）',
      detail: lowTypos.slice(0, 8).map(t => '第' + t.line + '段 ' + t.hit).join('；'),
    });
  }

  // —— 缺失产品检查（招标提及但投标未提及） ——
  const products = ['入侵防御', 'IPS', '堡垒机', '运维审计', 'HIDS', '主机入侵'];
  products.forEach(p => {
    const rHas = rfp.includes(p), bHas = bid.includes(p);
    if (rHas && !bHas) {
      report.p0.push({ level: 'danger', item: '产品覆盖缺失：' + p, detail: '招标文件中要求提供「' + p + '」，但投标文件中未检索到相关内容' });
    } else if (rHas && bHas) {
      report.p0.push({ level: 'ok', item: '产品覆盖：' + p, detail: '招标与投标均提及，投标原文：『' + textSnippet(bid, p) + '』' });
    }
  });

  // —— 报价检查 ——
  const bidMoney = bid.match(/([\d,]+(?:\.\d+)?)\s*万(?:元)?/g);
  if (bidMoney) {
    report.p1.push({ item: '报价信息', detail: '投标文件出现金额：' + bidMoney.slice(0, 8).join('、') + '（请人工核对总价与分项之和）', score: '待核对' });
  }

  // —— 评分项对照：优先从招标评分标准动态解析（与前端 bgLocal 一致） ——
  const criteria = extractCriteria(rfp);
  if (criteria.length) {
    matchCriteria(bid, criteria);
    report.criteria = criteria;
    criteria.forEach(c => {
      const reqs = (c.points || []).map(p=>p.req||p).join('、');
      const missing = (c.points || []).filter(p => !p.found);
      report.p1.push({
        item: c.name, max: c.max || '-', req: reqs.slice(0, 60) || '（招标未列明细）',
        found: c.foundTitle, status: c.foundTitle ? '有对应章节' : '未找到章节',
        score: c.foundTitle ? '待人工评估' : '0-低分',
        note: !c.foundTitle ? '投标文件中未检索到「' + c.name.slice(0, 12) + '」相关章节，该项可能失分'
              : (missing.length ? '缺失 ' + missing.length + '/' + (c.points||[]).length + ' 项要求点：' + missing.map(p => p.req || p).join('、').slice(0, 60) : '要求点已覆盖 ' + (c.covered || 0) + '%'),
        points: c.points,
      });
    });
  } else {
    // 兜底：硬编码评分项（仅在招标评分标准解析失败时使用，保证 p1 非空）
    [['技术方案','技术方案',20,'覆盖需求各安全域+针对性+创新性'],['实施方案','实施方案',10,'进度/人员/风险预案/SOC对接承诺'],['售后服务','售后服务',10,'备件/响应时间/重保方案'],['服务团队','服务团队',10,'≥4人+社保+角色+证书'],['既往案例','案例',5,'近三年IPS/HIDS/堡垒机案例'],['证明文件','认证证书',5,'ISO27001/20000/ITSS/CS/CCRC']].forEach(([label,kw,max,req]) => {
      const found = bid.includes(kw);
      report.p1.push({ item: label, max, req, found, status: found ? '已响应' : '未响应', score: found ? '待人工评估' : '0-低分', note: found ? '投标文件含' + kw + '章节' : '投标文件中未检索到' + kw + '相关内容，该项可能失分' });
    });
  }

  // summary 计数移至函数末尾（必须包含下面新增的混用条目 —— 2026-09-10 修复计数漏算）
  report.covered = refs.map(r => r.name);
  report.products = detectProducts(rfp, bid);
  // 投标合规扫描（三类混用检测：他厂名 / 其他客户名 / 无关产品；2026-09-10 扩展）
  report.compliance = scanComplianceServer(bid, rfp, report.project.name);
  // 三类「材料混用」一律进风险清单：与本次招标无关的客户名/厂商名/产品名出现在投标文件中，
  // 评审可能认定为响应文件与本项目无关或材料不实 → 存在废标风险（用户 2026-09-10 明确口径）
  const MIX_RISK = '材料混用风险：与本次招标无关的内容出现在响应文件中，评审可能认定为响应文件与本项目无关或材料不实，存在废标风险。';
  (report.compliance.vendors || []).forEach(h => report.p0.push({
    level: h.level, item: '材料混用·其他厂商名：' + h.name,
    detail: '投标文件中出现非青藤的其他网安厂商名称「' + h.name + '」。' + MIX_RISK + ' → …' + h.ctx + '…'
  }));
  (report.compliance.clients || []).forEach(h => report.p0.push(
    h.scope === 'case'
      ? { level: 'ok', item: '业绩案例·其他客户名：' + h.name,
          detail: '该名称出现在业绩/案例内容中（' + h.sector + '），属投标人既往项目必备信息，无需处理。 → …' + h.ctx + '…' }
      : { level: h.level, item: '材料混用·其他客户名：' + h.name + (h.full && h.full !== h.name ? '（' + h.full + '）' : ''),
          detail: '**正文**中出现本项目之外的其他客户名称「' + h.name + '」（' + h.sector + '），疑似复用其他客户材料时未清理。' +
            (h.inRfp ? '（招标文件中亦提及该名称，请确认属项目相关方后再处理。）' : MIX_RISK) + ' → …' + h.ctx + '…' }
  ));
  (report.compliance.products || []).forEach(h => report.p0.push(
    h.inRfp
      ? { level: 'ok', item: '招标亦提及的产品品类：' + h.name,
          detail: '招标文件与该技术部分均提及该品类，属对招标要求的应答内容（如招标要求"入侵检测"），无需处理。 → …' + h.ctx + '…' }
      : { level: h.level, item: '材料混用·无关产品：' + h.name,
          detail: '投标文件中出现非青藤产品线的产品名称' + h.name + '。' + MIX_RISK + ' → …' + h.ctx + '…' }
  ));
  // ===== 深度一致性扫描（2026-09-10 新增七项「编制质量」硬伤）=============================
  // 空白来源：用户拿外部 skill（bid-tech-review）对国开行项目的检查报告来对比，其中
  // 「他单位模板残留（所领导）」「指标自相矛盾（40M/50M/100M/500M）」「5×12 与 7×24 矛盾」
  // 「内部 HR 制度注水」四类本引擎此前完全没有对应探针。以下七项在国开行真实标书实测零误报后固化。
  report.deep = deepConsistencyScan(bid, rfp, report.project.name);
  (report.deep || []).forEach(d => report.p0.push({
    level: d.level, item: '【' + d.cat + '】' + d.item, detail: d.detail
  }));

  // summary（放在最后统计，确保含全部条目）
  report.p0.forEach(i => { if (i.level === 'danger') report.summary.danger++; else if (i.level === 'warn') report.summary.warn++; else report.summary.ok++; });
  return report;
}

// ===== 深度一致性扫描（2026-09-10 新增）=================================================
// 定位：与「材料混用扫描」互补——材料混用查"说了不该说的名字"，本扫描查"文件自己跟自己打架 / 抄了谁的模板"。
// 全部为文本层可判定项，无需招标文件即可跑（无 rfp 时自动跳过依赖 rfp 的 ②④）。
function deepConsistencyScan(bid, rfp, clientName) {
  const lines = String(bid || '').split('\n');
  const rfpText = String(rfp || '');
  const out = [];
  const add = (level, cat, item, detail) => out.push({ level, cat, item, detail });

  // ① 他单位建制口吻残留 —— 非本项目行业的单位体制称谓，整套模板未清理的铁证
  const INST_WORDS = {
    '科研院所': ['所领导', '所领导小组', '所长办公', '课题组', '科研处'],
    '院校': ['校长', '教务处', '班主任', '教研组', '学生处'],
    '医院': ['院长办公', '科室主任', '病患', '门诊', '护士长'],
    '部队/公安': ['支队', '大队', '中队', '首长', '官兵'],
    '政府机关': ['局长办公', '厅长', '市政府', '省政府', '本级财政'],
  };
  const instHits = {};
  lines.forEach((line, i) => {
    Object.keys(INST_WORDS).forEach(sector => {
      INST_WORDS[sector].forEach(w => {
        const at = line.indexOf(w);
        if (at >= 0) {
          const k = sector + '\u00b7' + w;
          (instHits[k] = instHits[k] || { lines: [], ctx: '' });
          instHits[k].lines.push(i + 1);
          if (!instHits[k].ctx) instHits[k].ctx = line.trim().slice(Math.max(0, at - 25), at + 35);
        }
      });
    });
  });
  Object.keys(instHits).forEach(k => {
    const h = instHits[k]; const p = k.split('\u00b7');
    add('danger', '他单位模板残留', '「' + p[1] + '」×' + h.lines.length + ' 处（' + p[0] + '口吻）',
      '出现' + p[0] + '建制的称谓「' + p[1] + '」共 ' + h.lines.length + ' 处（行 ' + h.lines.slice(0, 8).join('/') + '），'
      + '说明该章节整套复制自其他单位模板且未清理。属评标现场肉眼可见的编制瑕疵，'
      + '也是竞争对手发起"弄虚作假"质疑的低成本抓手。→ 改为本项目甲方对应称谓（如「行方领导/采购人应急领导小组」）。'
      + ' → …' + h.ctx + '…');
  });

  // ② 采购方式术语错误 —— 竞争性谈判/磋商项目里用了"招标"体系用词
  const MODE = /竞争性谈判/.test(rfpText) ? '谈判' : /竞争性磋商/.test(rfpText) ? '磋商'
    : /单一来源/.test(rfpText) ? '单一来源' : /询价/.test(rfpText) ? '询价'
    : /公开招标|邀请招标/.test(rfpText) ? '招标' : '';
  if (MODE === '谈判' || MODE === '磋商' || MODE === '单一来源' || MODE === '询价') {
    const BAD = [
      ['招标文件', '谈判文件'], ['招标人', '采购人'], ['投标人', '供应商'],
      ['评标委员会', '谈判小组'], ['中标通知书', '成交通知书'], ['投标文件', '响应文件'],
      ['开标', '开启响应文件'], ['废标', '响应无效'],
    ];
    BAD.forEach(pair => {
      const bad = pair[0], good = pair[1];
      const ls = [];
      lines.forEach((l, i) => { if (l.indexOf(bad) >= 0) ls.push(i + 1); });
      if (!ls.length) return;
      const inRfp = rfpText.indexOf(bad) >= 0;
      add(inRfp ? 'warn' : 'danger', '采购方式术语', '「' + bad + '」×' + ls.length + ' 处，应作「' + good + '」',
        '本项目为竞争性' + MODE + '，规范用词应为「' + good + '」，投标文件中出现「' + bad + '」共 ' + ls.length
        + ' 处（行 ' + ls.slice(0, 6).join('/') + '）。术语混用会让评审认为文件套用模板未校对。'
        + (inRfp ? '（注：采购文件本身亦出现该词，若属引用原文可保留，但自述部分必须统一为「' + good + '」。）' : ''));
    });
    // 反身指代：我方自称时用了"招标"（最高置信，几乎必错）
    const selfBad = [];
    lines.forEach((l, i) => { if (/(?:我司|我方|本公司|我公司|投标人)[^。；]{0,12}招标(?!代理|编号|方式)/.test(l)) selfBad.push(i + 1); });
    if (selfBad.length) {
      add('danger', '采购方式术语', '我方自述中误用「招标」×' + selfBad.length + ' 处',
        '竞争性' + MODE + '项目中，我方自述应称「谈判文件要求/响应文件」，出现「我司…招标要求」共 ' + selfBad.length
        + ' 处（行 ' + selfBad.slice(0, 6).join('/') + '）。→ 改为「我司根据谈判文件要求」。');
    }
  }

  // ③ 采购人口吻残留 —— 照抄采购文件原文未改成投标人称（"我行/我局…"）
  [['我行', '贵行'], ['我局', '贵局'], ['我委', '贵委'], ['我所', '贵所'], ['我校', '贵校']].forEach(pair => {
    const w = pair[0], good = pair[1];
    const ls = [], ctxs = [];
    lines.forEach((l, i) => { if (l.indexOf(w) >= 0) { ls.push(i + 1); if (ctxs.length < 2) ctxs.push(l.trim().slice(0, 55)); } });
    if (!ls.length) return;
    add('warn', '采购人口吻', '「' + w + '」×' + ls.length + ' 处，应作「' + good + '」',
      '投标文件应以投标人身份陈述，出现采购人自称「' + w + '」共 ' + ls.length + ' 处（行 ' + ls.slice(0, 8).join('/') + '），'
      + '多为照抄采购文件原文未改写。→ 改为「' + good + '…」或「采购人…」的投标人口吻逐条应答。'
      + (ctxs[0] ? ' → …' + ctxs[0] + '…' : ''));
  });

  // ④ 关键参数数值漂移 —— 同一指标在文件内出现多个不同数值（自相矛盾）
  const ANCHORS = [
    ['授权点数', /(\d[\d,]{3,})\s*点(?!击|位|评)/g],
    ['维保/质保年限', /(\d)\s*年[^。；]{0,4}(?:维保|保修|质保|服务期)/g],
    ['原厂专家人天', /(\d+)\s*人天/g, /培训|课程|课时|课件/],  // 第三项=排除语境
    ['驻场人数', /驻场[^。；]{0,10}?(\d+)\s*人(?!天)/g],
    ['故障到场时限', /(\d+)\s*小时内?[^。；]{0,6}(?:到场|到达|抵达)/g],
    ['备件更换时限', /(\d+)\s*小时内?[^。；]{0,10}(?:更换|替换)/g],
    ['服务时间窗', /(\d\s*[×xX*]\s*\d{1,2})/g],
    ['Agent 内存占用', /内存[^。；]{0,12}?(\d+)\s*[MG]B?/gi],
    ['CPU 占用', /CPU[^。；]{0,10}?(\d+)\s*[%％]/gi],
  ];
  ANCHORS.forEach(a => {
    const name = a[0], exclude = a[2] || null;
    const vals = {};
    lines.forEach((l, i) => {
      // 排除同名不同事项（如培训"2人天"）。窗口取前后各一行：表格单元格常被单独成行，
      // 「培训课程｜2人天」会被拆成两行，只看当前行会漏排。
      if (exclude && exclude.test((lines[i - 1] || '') + l + (lines[i + 1] || ''))) return;
      const re = new RegExp(a[1].source, a[1].flags.replace('g', '') + 'g');
      let m;
      while ((m = re.exec(l)) !== null) {
        // 归一写法后再比对：7×24 / 7*24 / 7x24 属同一口径，不算漂移
        const v = String(m[1]).replace(/,/g, '').replace(/\s/g, '').replace(/[xX*＊]/g, '×');
        (vals[v] = vals[v] || { n: 0, first: i + 1, ctx: '' });
        vals[v].n++;
        if (!vals[v].ctx) vals[v].ctx = l.trim().slice(Math.max(0, m.index - 20), m.index + 30);
        if (m.index === re.lastIndex) re.lastIndex++;
      }
    });
    const ks = Object.keys(vals);
    if (ks.length > 1) {
      const desc = ks.map(v => '【' + v + '】×' + vals[v].n + ' 处(行' + vals[v].first + ')').join('　vs　');
      const ctx = ks.map(v => '「' + v + '」…' + vals[v].ctx + '…').join(' ｜ ');
      add('warn', '指标自相矛盾', name + '：' + ks.length + ' 种口径（' + ks.join('/') + '）',
        '同一指标「' + name + '」在文件内出现多个不同数值：' + desc + '。'
        + '虽可能均满足招标上限，但直接暴露多来源拼凑未统一，谈判质询时难以自圆其说。'
        + '→ 统一为同一口径（建议以招标口径为主 + 一处厂商实测值）。证据：' + ctx);
    }
  });

  // ⑤ 文档内整段重复 —— 跨章节复制粘贴（表格注脚等正当重复已豁免）
  const seen = {};
  lines.forEach((l, i) => {
    const s = l.trim();
    if (s.length < 25) return;
    if (/^(注|说明|备注|注[：:１-９0-9])/.test(s)) return;      // 表格注脚，正当重复
    if (/^[\d\s．.、|｜\-—=*＊]+$/.test(s)) return;             // 目录/分隔符/页码
    (seen[s] = seen[s] || []).push(i + 1);
  });
  const dups = Object.keys(seen).filter(k => seen[k].length > 1)
    .sort((a, b) => b.length - a.length).slice(0, 8);
  if (dups.length) {
    add('warn', '内容重复', '整段重复 ' + dups.length + ' 组（跨章节复制）',
      '文件内存在完全相同的大段文字出现在多个章节（最长 ' + dups[0].length + ' 字）。'
      + '重复本身不废标，但反映章节拼凑，且一旦一处修订另一处不同步即形成自相矛盾。'
      + '→ 逐组核对：' + dups.map(k => '「' + k.slice(0, 28) + '…」(行' + seen[k].join('/') + ')').join('；'));
  }

  // ⑥ 内部管理制度/罚则残留 —— 把公司 HR 制度大段粘贴进标书（注水 + 观感差）
  const HR_CORE = ['罚款', '扣款', '全勤', '早退', '矿工', '记过', '记大过', '解雇', '员工转正', '员工手册', '警告（'];
  const hrLines = [];
  lines.forEach((l, i) => {
    const hits = HR_CORE.filter(w => l.indexOf(w) >= 0);
    if (hits.length >= 2) hrLines.push([i + 1, hits.join('/'), l.trim().slice(0, 50)]);
  });
  if (hrLines.length) {
    add('warn', '内部制度注水', '公司罚则/HR 制度残留 ' + hrLines.length + ' 处',
      '出现公司内部奖惩条款（' + hrLines.slice(0, 5).map(x => '行' + x[0] + '：' + x[1]).join('、') + '），'
      + '如「' + hrLines[0][2] + '」。此类内容与本项目履约无关，篇幅注水且观感差，'
      + '暴露"内部管理制度整段粘贴"。→ 删除或压缩为一页驻场管理摘要。');
  }

  // ⑦ 表单字段值域异常 —— 时间/年份类字段填了非年份值
  const YEAR_FIELDS = ['参加工作时间', '出生年月', '入职时间', '毕业时间', '取得时间', '发证时间'];
  const badFields = [];
  lines.forEach((l, i) => {
    YEAR_FIELDS.forEach(f => {
      const at = l.indexOf(f);
      if (at < 0) return;
      const tail = l.slice(at + f.length, at + f.length + 24).replace(/[\s|｜]/g, '');
      if (!tail) return;                                   // 表头行，值在下一行
      if (!/(19|20)\d{2}/.test(tail)) badFields.push([i + 1, f, tail.slice(0, 12)]);
    });
  });
  if (badFields.length) {
    add('warn', '表单字段异常', '时间类字段值域异常 ' + badFields.length + ' 处',
      '以下表格字段应填年份却填了其他值：' + badFields.slice(0, 6).map(x => '行' + x[0] + '「' + x[1] + '=' + x[2] + '」').join('、')
      + '。→ 按 (YYYY) 年份格式补全，并核对与简历其他栏目一致。');
  }
  return out;
}

// ===== 投标合规扫描（材料混用检测）=================================================================
// 用户口径（2026-09-10）：投标文件中出现【与本次招标无关的客户名称 / 无关厂商 / 无关产品】，
// 均属「材料混用」——评审可能认定为响应文件与本项目无关或材料不实 → 存在废标风险。
// 三类命中一律按 danger（最高档）上报，除非招标文件本身也提及（降为 warn，属集成/应答范围）。
const SERVER_VENDORS = [
'奇安信','深信服','天融信','启明星辰','绿盟科技','绿盟','山石网科','安恒信息','安恒','亚信安全','三六零','360安全','华为安全','新华三','H3C','迪普科技','安博通','盛邦安全','长亭科技','长亭','默安科技','知其安','亿格云','中孚信息','北信源','卫士通','格尔软件','信安世纪','江南天安','竹云','芯盾时代','威努特','六方云','珞安科技','知道创宇','梆梆安全','顶象技术','观安信息','中安星云','数安行','同盾科技','指掌易','网御星云','金山安全','火绒安全','微步在线','安天','信大捷安','炼石','红途科技','数牍','融安网络','国舜','东软安全','中新赛克','永信至诚','悬镜安全','斗象科技','华顺信安','长扬科技','天地和兴','中科微澜','任子行','吉大正元','天威诚信','安信天行','蔷薇灵动','云宏','安络科技','天融信科技','无声信息','四维创智','中电运行','格尔','江南信安','锐捷','绿盾','安码','中宇万通','东方中科','奇虎','猎鹰','博智','亚信','奇安','格如灵','峰信','汇哲','天融','任子行网络'
];

// —— 客户机构词表（金融行业：银行/保险/证券/基金/期货/登记结算）——
// ⚠️ 收录原则：优先机构全称与业界通用简称（人行/工行/招行/人寿/太保…）。
//    高危泛词不入表：`平安` `光大` `兴业` `中信`（这些只作全称的一部分收录），
//    否则日常语（"平安无事"）会误报。`开行` 同理只放在豁免表里，不上扫描表。
const CLIENT_ORGS = [
  { full:'国家开发银行', kws:['国家开发银行','国开行'], sector:'政策性银行' },
  { full:'中国进出口银行', kws:['中国进出口银行','进出口银行'], sector:'政策性银行' },
  { full:'中国农业发展银行', kws:['中国农业发展银行','农业发展银行','农发行'], sector:'政策性银行' },
  { full:'中国工商银行', kws:['中国工商银行','工商银行','工行'], sector:'银行' },
  { full:'中国农业银行', kws:['中国农业银行','农业银行','农行'], sector:'银行' },
  { full:'中国银行', kws:['中国银行'], sector:'银行' },
  { full:'中国建设银行', kws:['中国建设银行','建设银行','建行'], sector:'银行' },
  { full:'交通银行', kws:['交通银行','交行'], sector:'银行' },
  { full:'中国邮政储蓄银行', kws:['邮政储蓄银行','邮储银行','邮储'], sector:'银行' },
  { full:'招商银行', kws:['招商银行','招行'], sector:'银行' },
  { full:'兴业银行', kws:['兴业银行'], sector:'银行' },
  { full:'上海浦东发展银行', kws:['上海浦东发展银行','浦发银行','浦发'], sector:'银行' },
  { full:'中信银行', kws:['中信银行'], sector:'银行' },
  { full:'中国光大银行', kws:['光大银行'], sector:'银行' },
  { full:'中国民生银行', kws:['民生银行'], sector:'银行' },
  { full:'华夏银行', kws:['华夏银行'], sector:'银行' },
  { full:'广发银行', kws:['广发银行'], sector:'银行' },
  { full:'平安银行', kws:['平安银行'], sector:'银行' },
  { full:'北京银行', kws:['北京银行'], sector:'银行' },
  { full:'上海银行', kws:['上海银行'], sector:'银行' },
  { full:'宁波银行', kws:['宁波银行'], sector:'银行' },
  { full:'江苏银行', kws:['江苏银行'], sector:'银行' },
  { full:'南京银行', kws:['南京银行'], sector:'银行' },
  { full:'浙商银行', kws:['浙商银行'], sector:'银行' },
  { full:'渤海银行', kws:['渤海银行'], sector:'银行' },
  { full:'恒丰银行', kws:['恒丰银行'], sector:'银行' },
  { full:'中国人民银行', kws:['中国人民银行','人民银行'], sector:'央行' },
  { full:'中国人寿保险', kws:['中国人寿','人寿保险','人寿','国寿'], sector:'保险' },
  { full:'中国平安保险', kws:['中国平安','平安人寿','平安产险','平安财险','平安保险'], sector:'保险' },
  { full:'中国太平洋保险', kws:['太平洋保险','太平洋人寿','太保'], sector:'保险' },
  { full:'新华保险', kws:['新华保险','新华人寿'], sector:'保险' },
  { full:'泰康保险', kws:['泰康人寿','泰康保险','泰康'], sector:'保险' },
  { full:'中国人民保险', kws:['中国人民保险','人保财险','人保寿险','人保'], sector:'保险' },
  { full:'中国太平保险', kws:['太平人寿','太平财险','太平保险'], sector:'保险' },
  { full:'阳光保险', kws:['阳光保险','阳光人寿'], sector:'保险' },
  { full:'富德生命人寿', kws:['富德生命'], sector:'保险' },
  { full:'友邦保险', kws:['友邦保险','友邦'], sector:'保险' },
  { full:'中邮保险', kws:['中邮保险','中邮资管'], sector:'保险' },
  { full:'工银安盛人寿', kws:['工银安盛'], sector:'保险' },
  { full:'建信人寿', kws:['建信人寿'], sector:'保险' },
  { full:'中信保诚人寿', kws:['中信保诚'], sector:'保险' },
  { full:'华夏久盈资产', kws:['华夏久盈'], sector:'保险资管' },
  { full:'中信证券', kws:['中信证券'], sector:'证券' },
  { full:'国泰海通证券', kws:['国泰君安','国泰海通'], sector:'证券' },
  { full:'华泰证券', kws:['华泰证券'], sector:'证券' },
  { full:'招商证券', kws:['招商证券'], sector:'证券' },
  { full:'广发证券', kws:['广发证券'], sector:'证券' },
  { full:'海通证券', kws:['海通证券'], sector:'证券' },
  { full:'中信建投证券', kws:['中信建投'], sector:'证券' },
  { full:'申万宏源证券', kws:['申万宏源'], sector:'证券' },
  { full:'中国银河证券', kws:['银河证券'], sector:'证券' },
  { full:'国信证券', kws:['国信证券'], sector:'证券' },
  { full:'东方证券', kws:['东方证券'], sector:'证券' },
  { full:'光大证券', kws:['光大证券'], sector:'证券' },
  { full:'兴业证券', kws:['兴业证券'], sector:'证券' },
  { full:'平安证券', kws:['平安证券'], sector:'证券' },
  { full:'中金公司', kws:['中金公司'], sector:'证券' },
  { full:'华夏基金', kws:['华夏基金'], sector:'基金' },
  { full:'易方达基金', kws:['易方达'], sector:'基金' },
  { full:'南方基金', kws:['南方基金'], sector:'基金' },
  { full:'嘉实基金', kws:['嘉实基金','嘉实'], sector:'基金' },
  { full:'博时基金', kws:['博时基金'], sector:'基金' },
  { full:'天弘基金', kws:['天弘基金'], sector:'基金' },
  { full:'汇添富基金', kws:['汇添富'], sector:'基金' },
  { full:'中国期货市场监控中心', kws:['期货市场监控中心'], sector:'期货' },
  { full:'永安期货', kws:['永安期货'], sector:'期货' },
  { full:'中信期货', kws:['中信期货'], sector:'期货' },
  { full:'银河期货', kws:['银河期货'], sector:'期货' },
  { full:'海通期货', kws:['海通期货'], sector:'期货' },
  { full:'南华期货', kws:['南华期货'], sector:'期货' },
  { full:'华泰期货', kws:['华泰期货'], sector:'期货' },
  { full:'申银万国期货', kws:['申银万国'], sector:'期货' },
  { full:'中央国债登记结算公司', kws:['中央国债登记结算','中债登'], sector:'登记结算' },
  { full:'网联清算有限公司', kws:['网联清算'], sector:'清算' },
  { full:'上海证券交易所', kws:['上海证券交易所'], sector:'交易所' },
  { full:'深圳证券交易所', kws:['深圳证券交易所'], sector:'交易所' },
  { full:'中国证券登记结算', kws:['中国证券登记结算','中证登'], sector:'登记结算' },
];

// —— 本项目客户豁免：识别采购人并展开别称（含"开行""国开"等高危泛词，仅用于豁免）——
const CLIENT_ALIAS_EXT = {
  '国家开发银行': ['国家开发银行','国开行','国开','开行','开发银行','CDB'],
  '中国进出口银行': ['中国进出口银行','进出口银行'],
  '中国农业发展银行': ['中国农业发展银行','农业发展银行','农发行'],
  '中国人民银行': ['中国人民银行','人民银行'],
};
function detectProjectClientAliases(rfp, projName) {
  const aliases = [];
  const m = (rfp || '').match(/(?:招标人|采购人|招标单位|采购单位|采购机构)[\uFF1A:]\s*([^\n\r]{2,40})/);
  if (m) aliases.push(m[1].replace(/\s/g, ''));
  const src = ((projName || '') + ' ' + (rfp || '').slice(0, 800)).replace(/\s+/g, '');
  CLIENT_ORGS.forEach(o => { if (o.kws.some(k => src.includes(k))) aliases.push(o.full); });
  const out = new Set();
  aliases.forEach(a => {
    out.add(a);
    Object.keys(CLIENT_ALIAS_EXT).forEach(full => {
      if (a.includes(full) || full.includes(a)) CLIENT_ALIAS_EXT[full].forEach(x => out.add(x));
    });
    const core = a.replace(/(股份)?有限(责任)?公司|集团|总行|分行|中心/g, '');
    if (core.length >= 4) out.add(core);
  });
  return [...out];
}

// —— 飞书客户全量名单（自动同步自 bidding-check-workspace.html 的 window.__CLIENT_SALES__）——
// ⚠️ 勿手改：由 gen-engine-rules.js 从 skills/bidding-tendering/rules/clients.json 生成（2026-10-30 起）。浏览器版靠这份名单能扫出客户全称（如"中国华融资产管理股份有限公司"），
//    服务端缺失会导致两端结果不一致（实测少 2 条 ok 项）。改完须重启服务进程。
const SERVER_CLIENT_SALES = [
  '国联基金管理有限公司（中融基金管理有限公司）','中国银行保险信息技术管理有限公司北京分公司','全国中小企业股份转让系统有限责任公司',
  '首都机场集团有限公司北京大兴国际机场','中国民生银行股份有限公司信用卡中心','中国银行保险信息技术管理有限公司',
  '北京京管泰富基金管理有限责任公司','中国中信金融资产管理股份有限公司','中国期货市场监控中心有限责任公司',
  '农信银资金清算中心有限责任公司','中证机构间报价系统股份有限公司','中国再保险（集团）股份有限公司',
  '中国免税品（集团）有限责任公司','北京晶澳太阳能光伏科技有限公司','内蒙古蒙商消费金融股份有限公司',
  '国家外汇管理局中央外汇业务中心','华夏银行股份有限公司信用卡中心','中国银行股份有限公司辽宁省分行',
  '中信银行股份有限公司信用卡中心','国融证券股份有限公司北京分公司','国付宝信息科技有限公司（北京）',
  '吉林省吉高智慧交通科技有限公司','中央国债登记结算有限责任公司','中国人民财产保险股份有限公司',
  '成方金融信息技术服务有限公司','北京农村商业银行股份有限公司','中证信息技术服务有限责任公司',
  '中国人民保险集团股份有限公司','中国证券登记结算有限责任公司','中华联合财产保险股份有限公司',
  '北京宇信科技集团股份有限公司','中国银行股份有限公司吉林分行','中邮创业基金管理股份有限公司',
  '中国东方资产管理股份有限公司','中华联合人寿保险股份有限公司','中国华融资产管理股份有限公司',
  '中征（北京）征信有限责任公司','中国信达资产管理股份有限公司','阳光信用保证保险股份有限公司',
  '华夏久盈资产管理有限责任公司','中国长城资产管理股份有限公司','河北幸福消费金融股份有限公司',
  '丰田汽车金融（中国）有限公司','中国金谷国际信托有限责任公司','沈阳市勘察测绘研究院有限公司',
  '大连农村商业银行股份有限公司','新译信息科技（北京）有限公司','中国民航信息网络股份有限公司',
  '远景动力技术（河北）有限公司','北京聚众互动网络科技有限公司','BC教育咨询（北京）有限公司',
  '北京航天晨信科技有限责任公司','新奥（中国）燃气投资有限公司','首都医科大学附属北京中医医院',
  '中国人民银行数字货币研究所','北京中关村银行股份有限公司','中国农业再保险股份有限公司',
  '银保信科技（北京）有限公司','中国建筑科学研究院有限公司','北京金融资产交易所有限公司',
  '中国银行保险监督管理委员会','中国金融电子化集团有限公司','北京国际大数据交易有限公司',
  '中国民生银行股份有限公司','中国农业银行股份有限公司','中国工商银行股份有限公司',
  '中国国际金融股份有限公司','新华人寿保险股份有限公司','中国银河证券股份有限公司',
  '中信建投证券股份有限公司','泰康人寿保险有限责任公司','大家保险集团有限责任公司',
  '阳光保险集团股份有限公司','黑龙江省农村信用社联合社','中信百信银行股份有限公司',
  '工银瑞信基金管理有限公司','中金金融认证中心有限公司','国寿安保基金管理有限公司',
  '泰康资产管理有限责任公司','中邮人寿保险股份有限公司','北银金融科技有限责任公司',
  '吉林亿联银行股份有限公司','中国印钞造币集团有限公司','新华资产管理股份有限公司',
  '山西焦煤集团有限责任公司','北京现代信息技术有限公司','长城人寿保险股份有限公司',
  '中国融通财产保险有限公司','泰康养老保险股份有限公司','招商信诺资产管理有限公司',
  '北京中邮资产管理有限公司','新华养老保险股份有限公司','中银三星人寿保险有限公司',
  '瑞众人寿保险有限责任公司','方正富邦基金管理有限公司','中国科学院理论物理研究所',
  '新韩银行（中国）有限公司','北京中测安华科技有限公司','兴宝国际信托有限责任公司',
  '北京无问芯穹科技有限公司','国家税务总局大连市税务局','中国建设银行股份有限公司',
  '北京证券交易有限责任公司','泰康保险集团股份有限公司','北京现代汽车金融有限公司',
  '中国证券金融股份有限公司','华夏人寿保险股份有限公司','农银人寿保险股份有限公司',
  '华泰保险集团股份有限公司','建信基金管理有限责任公司','兴业金融租赁有限责任公司',
  '大连飞创信息技术有限公司','渤海国际信托股份有限公司','泰达宏利基金管理有限公司',
  '长安责任保险股份有限公司','昆仑健康保险股份有限公司','中汇人寿保险股份有限公司',
  '安联保险资产管理有限公司','北京人寿保险股份有限公司','中意资产管理有限责任公司',
  '华泰财险集团股份有限公司','华泰人寿集团股份有限公司','中信建投基金管理有限公司',
  '光大金控资产管理有限公司','光大兴陇信托有限责任公司','百年人寿保险股份有限公司',
  '中债资信评估有限责任公司','中信泰富钢铁贸易有限公司','华夏幸福基业股份有限公司',
  '中国外贸金融租赁有限公司','中国科学院高能物理研究所','吉林铭智量子科技有限公司',
  '中企网络通信技术有限公司','中信数字科技集团有限公司','贝宝支付（北京）有限公司',
  '中邮保险资产管理有限公司','国新国证基金管理有限公司','中国人民银行清算总中心',
  '辽宁省农村信用社联合社','吉林省农村信用社联合社','中国民生银行信用卡中心',
  '哈尔滨银行股份有限公司','煤层气国家工程研究中心','新奥天然气股份有限公司',
  '中国证券监督管理委员会','中国反洗钱监测分析中心','太平洋证券股份有限公司',
  '盛银消费金金融有限公司','中国银行股份有限公司','华夏银行股份有限公司',
  '中信银行股份有限公司','北京银行股份有限公司','东兴证券股份有限公司',
  '中信证券股份有限公司','中国人民银行征信中心','华夏基金管理有限公司',
  '嘉实基金管理有限公司','中国出口信用保险公司','中粮信托有限责任公司',
  '大连银行股份有限公司','吉林银行股份有限公司','盛京银行股份有限公司',
  '昆仑银行股份有限公司','国新证券股份有限公司','北银消费金融有限公司',
  '华能贵诚信托有限公司','中信集团有限责任公司','辽沈银行股份有限公司',
  '中意人寿保险有限公司','泰康基金管理有限公司','贵州珍酒酿酒有限公司',
  '丝路基金有限责任公司','国金基金管理有限公司','中加基金管理有限公司',
  '鹏扬基金管理有限公司','江海证券股份有限公司','国投泰康信托有限公司',
  '中银资产管理有限公司','国融证券股份有限公司','鑫诺卫星通讯有限公司',
  '北京国御科技有限公司','龙江银行股份有限公司','恒丰银行股份有限公司',
  '中银金融商务有限公司','银华基金管理有限公司','中证数据有限责任公司',
  '中邮理财有限责任公司','东方基金管理有限公司','民生证券股份有限公司',
  '中信信托有限责任公司','中信消费金融有限公司','中银理财有限责任公司',
  '五矿国际信托有限公司','国开证券股份有限公司','信达证券股份有限公司',
  '锦州银行股份有限公司','中融国际信托有限公司','中荷人寿保险有限公司',
  '蒙商银行股份有限公司','诚通证券股份有限公司','农银理财有限责任公司',
  '中国银行软件开发中心','泓德基金管理有限公司','华商基金管理有限公司',
  '友利银行中国有限公司','长盛基金管理有限公司','北银理财有限责任公司',
  '中金基金管理有限公司','亚洲基础设施投资银行','中邮财务有限责任公司',
  '国都证券股份有限公司','中天证券股份有限公司','江苏利港电力有限公司',
  '北京爱诗科技有限公司','航天信息股份有限公司','本溪市信息服务中心',
  '吉林省财税信息中心','四平市中心人民医院','黑龙江省人民检察院',
  '中国联通辽宁分公司','网联清算有限公司','中信云网有限公司',
  '中国农业发展银行','中银保险有限公司','易宝支付有限公司',
  '工银科技有限公司','财新传媒有限公司','中粮期货有限公司',
  '中国支付清算协会','西藏信托有限公司','沈阳城市建设学院',
  '倍通数据有限公司','华夏幸福消费金融','银河期货有限公司',
  '国家林业和草原局','中国进出口银行','沈阳市安宁医院',
  '大连商品交易所','中国证券业协会','中国科学院大学',
  '沈阳市妇婴医院','盘锦市中心医院','国家开发银行',
  '银河期货公司','营口大数据局','哈尔滨学院',
  '渠道培训','网田科技','泰康健投',
  '辽宁数据','大连医院','北清渠道',
  '华侨银行','中信信托'
];

// —— 无关产品品类词表（青藤产品线不覆盖的网安品类；青藤自家关键词自动豁免）——
const PRODUCT_CATEGORIES = [
  { name:'特权账号管理', kws:['特权账号管理','特权账号','账号管理平台','PAM'] },
  { name:'堡垒机/运维审计', kws:['堡垒机','运维审计','运维安全审计'] },
  { name:'数据库审计', kws:['数据库审计','数据库安全审计','数据库防火墙'] },
  { name:'Web应用防火墙', kws:['WAF','Web应用防火墙','Web应用防护'] },
  { name:'入侵防御/检测', kws:['入侵防御','入侵检测','IPS','IDS'] },
  { name:'日志审计/SIEM', kws:['日志审计','日志分析平台','SIEM'] },
  { name:'蜜罐/欺骗防御', kws:['蜜罐','欺骗防御'] },
  { name:'零信任', kws:['零信任','SDP'] },
  { name:'数据防泄漏', kws:['数据防泄漏','DLP'] },
  { name:'下一代防火墙', kws:['下一代防火墙','NGFW'] },
  { name:'上网行为管理', kws:['上网行为管理'] },
  { name:'抗DDoS', kws:['抗拒绝服务','DDoS防护','抗D'] },
  { name:'邮件安全', kws:['邮件安全网关','邮件安全'] },
  { name:'沙箱/未知威胁检测', kws:['沙箱','未知威胁检测'] },
  { name:'统一身份认证', kws:['统一身份认证','单点登录','SSO','IAM'] },
  { name:'密钥管理/密码机', kws:['密钥管理','密码机','KMS'] },
  { name:'网络准入', kws:['网络准入','终端准入','NAC'] },
  { name:'网闸/安全隔离', kws:['网闸','安全隔离与信息交换','光闸'] },
  { name:'VPN/安全接入', kws:['VPN','安全接入平台'] },
  { name:'流量分析/NDR', kws:['全流量','流量分析','NDR','APT检测'] },
  { name:'代码审计', kws:['代码审计','代码安全审计'] },
  { name:'云安全资源池', kws:['云安全资源池','CNAPP','CSPM'] },
  { name:'数据脱敏', kws:['数据脱敏','数据库脱敏'] },
];

function scanComplianceServer(bid, rfp, projName) {
  const out = { vendors: [], clients: [], products: [] };
  if (!bid) return out;
  const rfpText = rfp || '';
  const myBrands = ['青藤','藤云','万相','无相','蜂巢','深睿'];
  const ctxOf = (t, kw) => {
    const i = t.indexOf(kw);
    return t.slice(Math.max(0, i - 45), i + kw.length + 55).replace(/\s+/g, ' ').trim();
  };

  // ① 他厂厂商名（材料混用 → 废标风险）
  const vendorHits = [];
  SERVER_VENDORS.forEach(v => {
    if (v.length < 2) return;
    if (myBrands.some(b => v.includes(b))) return;
    if (bid.includes(v)) vendorHits.push(v);
  });
  // 子串去重：只报最长名（"绿盟科技"命中后不再报"绿盟"、"天融信"不再报"天融"）
  vendorHits.sort((a, b) => b.length - a.length);
  const kept = [];
  vendorHits.forEach(v => {
    if (kept.some(o => o.includes(v))) return;
    kept.push(v);
    out.vendors.push({ type:'vendor', name:v, ctx: ctxOf(bid, v), level:'danger' });
  });

  // ② 其他客户名（豁免本项目客户；业绩案例语境属正当；2 字简称需机构语境）
  const exempt = detectProjectClientAliases(rfpText, projName);
  const seenC = new Set();
  CLIENT_ORGS.forEach(o => {
    const hit = o.kws.filter(k => k.length >= 2 && bid.includes(k)).sort((a, b) => b.length - a.length)[0];
    if (!hit || seenC.has(hit)) return;
    if (exempt.some(e => e && (hit.includes(e) || e.includes(hit)))) return;
    const at = bid.indexOf(hit);
    const ls = bid.lastIndexOf('\n', at) + 1;
    const le = bid.indexOf('\n', at);
    const line = bid.slice(ls, le < 0 ? bid.length : le);
    // ⚠️ 业绩/案例语境必须豁免（2026-09-10 实测误报 4 处）：投标人列举既往项目时，
    //    必然出现其他客户名（如"新华人寿保险股份有限公司微隔离系统建设项目"），属资格业绩必备信息。
    const isCase = /(业绩|案例|项目经验|类似项目|主要项目|实施经历|既往|过往|承担过|承接过|中标|验收)/.test(line)
      || (/有限公司|股份有限公司|有限责任公司/.test(line) && /项目/.test(line))
      || ((line.match(/项目/g) || []).length >= 2)   // 业绩行常连列多个项目名（"…风控项目、…驻场项目"）
      || (/[^\n]{0,12}项目[、，,]/.test(line) && /(银行|保险|证券|期货|基金|公司|中心)/.test(line));
    // ⚠️ 2 字简称的语境界定：必须在机构语境内，否则「员工行为」会命中「工行」
    if (!isCase && hit.length <= 2 &&
        !/(银行|保险|证券|期货|基金|资管|信托|贵行|贵司|该行|客户|采购人|招标人|用户单位)/.test(
          bid.slice(Math.max(0, at - 12), at + hit.length + 12))) return;
    seenC.add(hit);
    out.clients.push({
      type:'client', name:hit, full:o.full, sector:o.sector, ctx: ctxOf(bid, hit),
      scope: isCase ? 'case' : 'body',
      level: isCase ? 'ok' : (rfpText.includes(hit) ? 'warn' : 'danger'),
      inRfp: rfpText.includes(hit)
    });
  });

  // ②b 飞书客户全量名单（③ 家以上；与浏览器版 window.__CLIENT_SALES__ 逐字同步）
  //    ⚠️ 两端不一致的典型来源：浏览器版能扫出「新华人寿保险股份有限公司」「中国华融资产管理股份有限公司」
  //       这类客户**全称**（靠飞书名单），服务端若无此表就会少报 → 用户自己跑工作台查得出来、服务端查不出来。
  //       同步入口：`node ~/WorkBuddy/招投标Skill/gen-engine-rules.js`（改完须重启服务进程）。
  SERVER_CLIENT_SALES.forEach(c => {
    const short = c.replace(/(股份有限公司|有限责任公司|有限公司|总公司|公司)$/g, '').replace(/\s/g, '');
    const hit = [c, short].filter(n => n && n.length >= 4)
      .sort((a, b) => b.length - a.length).find(n => bid.includes(n));
    if (!hit || seenC.has(hit)) return;
    if (exempt.some(e => e && (hit.includes(e) || e.includes(hit)))) return;
    const at = bid.indexOf(hit);
    const ls = bid.lastIndexOf('\n', at) + 1;
    const le = bid.indexOf('\n', at);
    const line = bid.slice(ls, le < 0 ? bid.length : le);
    const isCase = /(业绩|案例|项目经验|类似项目|主要项目|实施经历|既往|过往|承担过|承接过|中标|验收)/.test(line)
      || (/有限公司|股份有限公司|有限责任公司/.test(line) && /项目/.test(line))
      || ((line.match(/项目/g) || []).length >= 2)
      || (/[^\n]{0,12}项目[、，,]/.test(line) && /(银行|保险|证券|期货|基金|公司|中心)/.test(line));
    if (!isCase && hit.length <= 2 &&
        !/(银行|保险|证券|期货|基金|资管|信托|贵行|贵司|该行|客户|采购人|招标人|用户单位)/.test(
          bid.slice(Math.max(0, at - 12), at + hit.length + 12))) return;
    seenC.add(hit);
    out.clients.push({
      type:'client', name:hit, full:c, sector:'飞书客户', ctx: ctxOf(bid, hit),
      scope: isCase ? 'case' : 'body',
      level: isCase ? 'ok' : (rfpText.includes(hit) ? 'warn' : 'danger'),
      inRfp: rfpText.includes(hit)
    });
  });

  // ③ 无关产品（品类词 + 产品化后缀才算"产品名"；青藤自家能力豁免；招标亦提及降级）
  const qtKws = [];
  SERVER_PRODUCTS.forEach(p => p.kws.forEach(k => qtKws.push(k)));
  const PROD_SUFFIX = '(?:系统|平台|软件|管理系统|管理平台|设备|一体机|网关|解决方案|中间件|引擎|套件)';
  const seenP = new Set();
  PRODUCT_CATEGORIES.forEach(c => {
    const hit = c.kws.find(k => k.length >= 2 && bid.includes(k));
    if (!hit || seenP.has(c.name)) return;
    if (qtKws.some(q => hit.includes(q) || q.includes(hit))) return; // 青藤自家能力
    // ⚠️ 仅"能力词"不算产品名（2026-09-10 实测 7/9 误报）：以下都属正当内容——
    //    「可疑特权账号排查」「日志审计等多个功能模块」「控制台支持统一身份认证」「OpenVPN弱口令」
    //    「通过堡垒机登录主机进行操作」（描述客户既有环境）。必须是「品类词 + 产品化后缀」
    //    才判定为产品名（如「特权账号管理系统」），把能力词误判为无关产品会淹没真问题。
    const esc = hit.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (!new RegExp(esc + '\\s*' + PROD_SUFFIX).test(bid)) return;
    seenP.add(c.name);
    out.products.push({
      type:'product', name:c.name + '（' + hit + '）', ctx: ctxOf(bid, hit),
      // 招标文件亦提及 → 属对招标要求的应答（如招标要求"入侵检测"，投标写"入侵检测模块"），不再报风险
      level: rfpText.includes(hit) ? 'ok' : 'danger',
      inRfp: rfpText.includes(hit)
    });
  });

  out.vendors = out.vendors.slice(0, 30);
  out.clients = out.clients.slice(0, 30);
  out.products = out.products.slice(0, 30);
  return out;
}

// 仅绑定本机回环地址 127.0.0.1，拒绝同网段其他设备访问（安全加固）
server.listen(PORT, '127.0.0.1', () => {
  console.log('BidGuard 本地服务已启动（仅本机回环）: http://127.0.0.1:' + PORT);
  console.log('上传目录:', UPLOAD_DIR);
});

// 全局异常兜底：防止单个请求处理中的未捕获异步异常导致整个进程崩溃（服务仍持续可用）
process.on('uncaughtException', (err) => {
  console.error('[uncaughtException]', (err && err.stack) || err);
});
process.on('unhandledRejection', (reason) => {
  console.error('[unhandledRejection]', reason);
});
