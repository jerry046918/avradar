// ui/yaml.js（WebUI YAML 子集序列化/解析）行为锚点测试
//
// 运行方式（零构建、零框架，需 Node >= 22——仓库无 package.json，
// .js 模块靠 Node 的模块语法自动识别；Node 20 需加 --experimental-detect-module）：
//
//   node unittest/js/yaml.test.mjs
//
// 覆盖：序列化引号策略 / 类型还原 / PyYAML 默认缩进风格 / 注释 / 流式集合 /
//       序列项内联映射 / 真实配置形状整档解析 / round-trip 一致性 / 恶意输入拒绝。
// 已知与 PyYAML(safe_load, YAML 1.1) 的七处分歧见文件尾部 SKIP 用例注释——
// 配置文件域内不会出现这些形态，按评审决议记录分歧而不修。
import assert from 'node:assert/strict';
import { yamlDump, yamlLoad } from '../../avradar/webui/js/ui/yaml.js';

let pass = 0, fail = 0, skip = 0;

function test(name, fn) {
    try {
        fn();
        pass++;
    } catch (e) {
        fail++;
        console.error(`FAIL  ${name}\n      ${e.message.split('\n').join('\n      ')}`);
    }
}

function skipTest(name, reason, fn) {
    // 行为当前确实如此（fn 会通过），但与 PyYAML 分歧：锚定现状 + 注明分歧，
    // 未来若对齐 PyYAML，把用例从 skip 区移入 test 区并改断言即可
    try {
        fn();
        skip++;
        console.log(`SKIP  ${name} — ${reason}`);
    } catch (e) {
        fail++;
        console.error(`FAIL(应在 SKIP 内稳定)  ${name}: ${e.message}`);
    }
}

const eq = (actual, expected) => assert.deepStrictEqual(actual, expected);
const throws = fn => assert.throws(fn);

// ==================== 序列化 ====================

test('PyYAML 风格序列缩进', () =>
    eq(yamlDump({ a: ['x', 'y'] }), 'a:\n- x\n- y\n'));

test('嵌套映射', () =>
    eq(yamlDump({ a: { b: { c: 1 } } }), 'a:\n  b:\n    c: 1\n'));

test('空集合', () =>
    eq(yamlDump({ m: {}, l: [] }), 'm: {}\nl: []\n'));

test('标量类型', () =>
    eq(yamlDump({ n: null, t: true, f: false, i: 42, fl: 1.5, s: 'hi' }),
        'n: null\nt: true\nf: false\ni: 42\nfl: 1.5\ns: hi\n'));

test('需引号字符串（空/指示符开头/歧义/布尔数字面量）', () =>
    eq(yamlDump({ a: '', b: '{num}', c: '#x', d: 'true', e: '8080', f: "it's", g: 'a: b', h: 'sp ' }),
        "a: ''\nb: '{num}'\nc: '#x'\nd: 'true'\ne: '8080'\nf: it's\ng: 'a: b'\nh: 'sp '\n"));

test('换行/控制字符走双引号转义', () =>
    eq(yamlDump({ a: 'x\ny' }), 'a: "x\\ny"\n'));

test('URL 纯文本（冒号后无空格不歧义）', () =>
    eq(yamlDump({ u: 'http://h:1/x/' }), 'u: http://h:1/x/\n'));

test('序列项内联映射（PyYAML 同款形态）', () =>
    eq(yamlDump({ l: [{ name: 'a', v: 1 }, { name: 'b', v: 2 }] }),
        "l:\n- name: a\n  v: 1\n- name: b\n  v: 2\n"));

test('序列内空集合', () =>
    eq(yamlLoad(yamlDump({ l: [[], [1], {}] })), { l: [[], [1], {}] }));

// ==================== 解析 ====================

test('同缩进序列（PyYAML dump 风格）', () =>
    eq(yamlLoad('required_keys:\n- title\n- actress\nnext: 1\n'),
        { required_keys: ['title', 'actress'], next: 1 }));

test('深缩进序列（手写风格）', () =>
    eq(yamlLoad('required_keys:\n  - title\n  - actress\n'), { required_keys: ['title', 'actress'] }));

test('注释：整行/行尾/引号内', () =>
    eq(yamlLoad('# 顶注\na: 1 # 行尾注\nb: "x # 不算注释"\nc: 2\n'),
        { a: 1, b: 'x # 不算注释', c: 2 }));

test('类型还原与 PyYAML 1.1 对齐', () =>
    eq(yamlLoad("a: null\nb: ~\nc: true\nd: False\ne: yes\nf: no\ng: 12\nh: 1.5\ni: 0x1f\nj: '引号保持'\nk:\n"),
        { a: null, b: null, c: true, d: false, e: true, f: false, g: 12, h: 1.5, i: 31, j: '引号保持', k: null }));

test('引号转义：单引号加倍 / 双引号 \\n / \\uXXXX', () =>
    eq(yamlLoad("a: 'it''s'\nb: \"a\\nb\"\nc: \"\\u00e9\"\n"), { a: "it's", b: 'a\nb', c: 'é' }));

test('流式集合含嵌套', () =>
    eq(yamlLoad('a: {}\nb: []\nc: {x: 1, y: [2, 3]}\n'), { a: {}, b: [], c: { x: 1, y: [2, 3] } }));

test('流式映射空值', () =>
    eq(yamlLoad('a: {x: , y: 1}\n'), { a: { x: null, y: 1 } }));

test('引号键（#开头 / 含冒号）', () =>
    eq(yamlLoad("'#回收站': 1\n\"a:b\": 2\n"), { '#回收站': 1, 'a:b': 2 }));

test('行内 # 紧贴值不算注释', () =>
    eq(yamlLoad('a: v#x\n'), { a: 'v#x' }));

test('多行块结构', () =>
    eq(yamlLoad('network:\n  proxy_server: http://h:1\n  retry: 3\nscanner:\n  input_directory: null\n'),
        { network: { proxy_server: 'http://h:1', retry: 3 }, scanner: { input_directory: null } }));

test('4 空格缩进的手写嵌套', () =>
    eq(yamlLoad('a:\n    b:\n        c: 1\n'), { a: { b: { c: 1 } } }));

test('CRLF 行尾', () =>
    eq(yamlLoad('a: 1\r\nb: 2\r\n'), { a: 1, b: 2 }));

test('空文档 / 纯注释 / 前导 ---', () => {
    eq(yamlLoad(''), null);
    eq(yamlLoad('# nothing\n\n'), null);
    eq(yamlLoad('---\na: 1\n'), { a: 1 });
});

test('序列项内联映射（含续行与其下同级序列）', () =>
    eq(yamlLoad('l:\n- name: a\n  v:\n  - 1\n  - 2\n- name: b\nafter: ok\n'),
        { l: [{ name: 'a', v: [1, 2] }, { name: 'b' }], after: 'ok' }));

test('重复键后者生效（对齐 PyYAML）', () =>
    eq(yamlLoad('a: 1\na: 2\n'), { a: 2 }));

test('孤立 P 为字符串（Duration 合法性归后端 schema 管）', () =>
    eq(yamlLoad('a: P\n'), { a: 'P' }));

// ==================== 真实配置形状整档 ====================

test('配置形状整档（含注释与全类型）', () => {
    const doc = [
        '# AVRadar 配置',
        'scanner:',
        '  filename_extensions:',
        '  - mp4',
        '  - iso   # 光盘镜像',
        '  ignored_folder_name_pattern:',
        '    - ".unwanted"',
        "    - '@Recycle'",
        "    - '#回收站'",
        '  input_directory: /app/media',
        '  minimum_size: 50MB',
        'network:',
        '  proxy_server: null',
        '  retry: 3',
        '  timeout: PT30S',
        '  proxy_free: {}',
        'crawler:',
        '  selection:',
        '    normal: [mgstage, jav321]',
        '  hardworking: false',
        'summarizer:',
        '  path:',
        "    output_folder_pattern: '/app/media/output/{num}'",
        "    basename_pattern: '{num}'",
        '    hard_link: true',
        'translator:',
        '  engine: null',
        '  fields: {title: true, plot: false}',
        'webui:',
        '  port: 8080',
        '  token: null',
    ].join('\n');
    eq(yamlLoad(doc), {
        scanner: {
            filename_extensions: ['mp4', 'iso'],
            ignored_folder_name_pattern: ['.unwanted', '@Recycle', '#回收站'],
            input_directory: '/app/media',
            minimum_size: '50MB',
        },
        network: { proxy_server: null, retry: 3, timeout: 'PT30S', proxy_free: {} },
        crawler: { selection: { normal: ['mgstage', 'jav321'] }, hardworking: false },
        summarizer: { path: { output_folder_pattern: '/app/media/output/{num}', basename_pattern: '{num}', hard_link: true } },
        translator: { engine: null, fields: { title: true, plot: false } },
        webui: { port: 8080, token: null },
    });
});

// ==================== round-trip ====================

test('边界值 round-trip', () => {
    const tricky = {
        s: ['', '{num}', '#x', '@r', '-d', 'a: b', 'x #y', 'true', 'no', '0123', '2026-01-02', 'sp ace', "q'uote", 'tab\tx'],
        n: [null, true, false, 0, -5, 3.14, 1000],
        l: [[], [1, 'a', null], [{ a: 1, b: [{ c: '深' }] }]],
        m: { '键': '值', nested: { empty: {} } },
    };
    eq(yamlLoad(yamlDump(tricky)), tricky);
});

test('带引号键的 round-trip（# 开头 / 含冒号 / 含空格）', () => {
    const keyed = { '#回收站': 1, 'a:b': 2, '键 侠': 3, "'引号键'": 4, '5': '数字样式键' };
    eq(yamlLoad(yamlDump(keyed)), keyed);
});

// ==================== 恶意/不支持输入：必须明确报错 ====================

test('不支持与非法输入一律报错', () => {
    throws(() => yamlLoad('a:\n\tb: 1\n'));            // Tab 缩进
    throws(() => yamlLoad('a: |\n  x\n'));             // 块标量
    throws(() => yamlLoad('a: >\n  x\n'));             // 折叠标量
    throws(() => yamlLoad('a: &x 1\n'));               // 锚点
    throws(() => yamlLoad('a: *x\n'));                 // 别名
    throws(() => yamlLoad('a: !!str 1\n'));            // 标签
    throws(() => yamlLoad("a: 'x\n"));                 // 引号未闭合
    throws(() => yamlLoad('a: 1\n- x\n'));             // 孤立序列项
    throws(() => yamlLoad('a:\n    b: 1\n  c: 2\n'));  // 缩进跳层
    throws(() => yamlLoad('a: {x 1}\n'));              // 流式格式错误
    throws(() => yamlLoad('a 1\n'));                   // 键后缺冒号
    throws(() => yamlDump({ bad: NaN }));              // 非有限数拒绝写出
});

// ==================== 已知 PyYAML 分歧（SKIP 区，评审决议：记录不修） ====================

skipTest('分歧：08 前导零整数', '本模块按 YAML 1.2 解析为数字 8；PyYAML(YAML 1.1) 解析为字符串 "08"。配置域无前导零数字，序列化侧已对 "08" 加引号，仅手写输入有此分歧', () => {
    eq(yamlLoad('a: 08\n'), { a: 8 });
});

skipTest('分歧：1e5 无点科学计数', '本模块解析为数字 100000；PyYAML(1.1) 要求浮点含小数点，解析为字符串 "1e5"。配置域数字均出自序列化回写（带引号），仅手写输入有此分歧', () => {
    eq(yamlLoad('a: 1e5\n'), { a: 100000 });
});

skipTest('分歧：- - a 内联嵌套序列', '本模块将第二层 "- a" 解析为字符串 "- a"；PyYAML 解析为嵌套序列 [["a"]]。配置结构无嵌套序列，遇此形态建议显式分层书写', () => {
    eq(yamlLoad('- - a\n'), ['- a']);
});

skipTest("分歧：don't # c 词中撇号与注释", '本模块的注释剥离对整行做引号追踪，"don\'t" 的词中撇号被当作未闭合单引号，其后的 # 不再视为注释，值为 "don\'t # c"；PyYAML 只在值首识别引号，剥离注释后值为 "don\'t"。配置域含撇号/井号的值均出自序列化回写（带引号），不受影响', () => {
    eq(yamlLoad("a: don't # c\n"), { a: "don't # c" });
});

skipTest('分歧：017 前导零', '本模块按十进制解析为 17；PyYAML(YAML 1.1) 将前导零视为八进制解析为 15。配置域无前导零数字；序列化侧对 "017" 字符串会加引号保类型', () => {
    eq(yamlLoad('a: 017\n'), { a: 17 });
});

skipTest('分歧：流式键含冒号 {http://x: 1}', '本模块流式解析在第一个 ":" 处切分键，得到 {"http": "//x: 1"}；PyYAML 的流式纯文本键允许"冒号后非空格"，得到 {"http://x": 1}。配置域 proxy_free 键为爬虫 id（无冒号），不受影响', () => {
    eq(yamlLoad('m: {http://x: 1}\n'), { m: { http: '//x: 1' } });
});

skipTest('分歧：1_000 下划线数字', '本模块解析为字符串 "1_000"；PyYAML(YAML 1.1) 允许整数含下划线解析为 1000。配置域数字均出自序列化回写（无下划线形态）', () => {
    eq(yamlLoad('a: 1_000\n'), { a: '1_000' });
});

// ==================== 汇总 ====================

console.log(`\n${pass} passed, ${fail} failed, ${skip} skipped (已知 PyYAML 分歧)`);
process.exit(fail ? 1 : 0);
