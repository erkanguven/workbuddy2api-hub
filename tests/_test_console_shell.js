/* 控制台骨架与筛选的契约：新导航结构、筛选语义与既有行为的边界。
 *
 * 这一轮把界面从「顶部页签」改成「左侧分组菜单」，动的是导航的呈现层，
 * 所以这里钉住三件事：
 *
 *   1. 骨架：左侧菜单里的既有按钮保持原顺序，并包含一级「接入」入口；
 *      书签与首屏选页的那份清单也必须同步；「模型管理 / 请求记录」
 *      是内容入口，不是新页面，所以不进入页面清单，也改不了 ?tab=。
 *   2. 筛选：账号、模型、最近请求三处筛选只改显示，不改批量操作的原始范围；
 *      模型被筛掉时勾选状态不能丢——全选/反选必须仍按整份目录算。
 *   3. 概览：健康度与 Token 分布只用已经加载过的数据，不发新请求，也不把
 *      当前页的分布说成历史趋势。
 *
 * Run with Node: node tests/_test_console_shell.js
 */
'use strict';
const assert = require('assert');
const {dashboardHtml, dashboardScript} = require('./_dashboard_source.js');
const dom = require('./_dom_stub.js');

const html = dashboardHtml();
const script = dashboardScript();

let checks = 0;
function check(ok, label, extra) {
  assert.ok(ok, label + (extra === undefined ? '' : '  -> ' + extra));
  checks += 1;
}

/* ---- 1. 结构：导航被搬进左侧菜单，既有入口保持顺序并新增「接入」 -------- */

check(/class="console-sidebar" id="consoleSidebar"/.test(html),
  '缺少左侧控制台菜单容器 #consoleSidebar');
check(/class="console-shell"/.test(html), '缺少控制台外层 .console-shell');
check(/class="console-contextbar"/.test(html), '缺少内容区上下文条 .console-contextbar');

// 主菜单按钮：既有 id 与页面指向保持不变，接入作为独立入口加入。
const NAV = [
  ['btnNavGateway', 'gateway', 'switchMainTab(\'gateway\')'],
  ['btnNavAccounts', 'accounts', 'switchMainTab(\'accounts\')'],
  ['btnNavTasks', 'tasks', 'switchMainTab(\'tasks\')'],
  ['btnNavTasks', 'tasks', null],
];
const navButtons = [...html.matchAll(/<button class="main-nav-btn[^"]*" id="(btnNav\w+)"[^>]*>/g)].map(m => m[1]);
const EXPECTED = ['btnNavGateway', 'btnNavAccounts', 'btnNavApi', 'btnNavTasks', 'btnNavMedia', 'btnNavAnalytics',
                  'btnNavLogs', 'btnNavUrnetwork', 'btnNavAgents', 'btnNavSettings'];
check(JSON.stringify(navButtons) === JSON.stringify(EXPECTED),
  '左侧菜单主导航顺序或入口不符合预期，实得 ' + navButtons.join(','));

// 每个按钮仍指向原来的页面。
  ['gateway', 'accounts', 'tasks', 'media', 'analytics', 'urnetwork', 'agents', 'api', 'settings', 'logs'].forEach(key => {
  const id = 'btnNav' + key.charAt(0).toUpperCase() + key.slice(1);
  check(new RegExp('id="' + id + '"[^>]*onclick="switchMainTab\\(\'' + key + '\'\\)"').test(html),
    id + ' 应当仍然切到 ' + key + ' 页');
});

// 新增的两个入口是内容入口，不是新页面：不进页面清单，也不带 btnNav 前缀
// （页面清单按 id 前缀推导，带上前缀就会被当成可隐藏/可切换的页面）。
check(!/class="main-nav-btn[^\"]*" id="btnNav(?:Models|Requests)"/.test(html),
  '模型管理 / 请求记录不应被当成主页面');
check(/id="btnNavModels"[^>]*onclick="openModelCatalog\(\)"/.test(html),
  '模型管理应当是跳到模型清单的内容入口');
check(/id="btnNavRequests"[^>]*onclick="openRecentRequests\(\)"/.test(html),
  '请求记录应当是跳到最近请求的内容入口');
check(html.includes('id="gatewayModelsSection"') && html.includes('id="recentRequestsSection"'),
  '两个内容入口需要稳定锚点');

// 内容入口是独立「页面」而不只是滚动定位：切到模型管理 / 请求记录时，网关页里
// 其它区块要整块收起，左侧也只保留一个选中态。
check(/function applyConsoleView\(view\)/.test(script), '缺少内容入口的视图切换');
const view = script.slice(script.indexOf('function setConsoleNavActive('),
                          script.indexOf('function openModelCatalog('));
check(/console-view-hidden/.test(view), '切换视图要把非当前区块收起');
// 选中内容入口时要先清掉父级主导航的选中态。断言的是「清」这个动作，不是某个
// 具体选择器：原先这里匹配 `.console-sidebar .main-nav-btn.active`，而那条选择器
// 会连带命中侧栏里的设置/日志等一级按钮，网关视图每重算一次就把它们的高亮摘掉
// （详见 _test_nav_aria_current.js）。现在收窄成三个视图入口的 id，语义没变。
check(/(?:main-nav-btn|#btnNav(?:Gateway|Models|Requests))[\s\S]{0,200}classList\.remove\('active'\)/.test(view),
  '选中内容入口时必须先清掉父级主导航的选中态');
check(/classList\.toggle\('active', on\)/.test(view), '内容入口之间应当互斥，只保留一个选中');
check(/openModelCatalog\(\)\{[\s\S]{0,200}applyConsoleView\('models'\)/.test(script),
  '模型管理要切到自己的视图');
check(/openRecentRequests\(\)\{[\s\S]{0,200}applyConsoleView\('requests'\)/.test(script),
  '请求记录要切到自己的视图');
check(/if\(!window\.__NEXT_UI__ && tab === 'gateway'\) applyConsoleView\('overview'\)/.test(script),
  '从左侧菜单回到网关页时应回到概览视图');
check(/\.console-view-hidden\{display:none!important\}/.test(html),
  '缺少视图收起的样式');
check(/#pulse:not\(\.console-view-hidden\)\{display:grid;/.test(html) &&
      !/#pulse[^{]*\{[^}]*display:grid!important/.test(html),
  '两套布局共享概览网格，不能用强制显示覆盖控制台隐藏规则');
check(/#pulse:not\(\.console-view-hidden\)\{grid-template-columns:minmax\(0,1fr\)/.test(html),
  '窄屏传统布局也应将趋势与账号概况改为单列');
check(script.includes('if(window.refreshPulse) window.refreshPulse()') &&
      script.includes("const overview = realm && el('pulse').offsetWidth") &&
      script.includes('window.refreshPulse = refresh;'),
  '传统布局与新版应复用可见概览的实时负载和趋势刷新入口');
{
  const open = script.slice(script.indexOf('function openPulseAccounts()'),
                            script.indexOf('function accountsSectionBody()'));
  const calls = [];
  let separate = false;
  const win = {__NEXT_UI__:false};
  const run = new Function('window','document','accountsSeparateTab','switchMainTab',
    'applyAccountsCollapsed','nextGo',open + '\nreturn openPulseAccounts;')(
    win,{getElementById:id=>({scrollIntoView:()=>calls.push(id)})},()=>separate,
    tab=>calls.push(tab),collapsed=>calls.push(collapsed),tab=>calls.push('next-'+tab));
  run();
  check(JSON.stringify(calls) === '["accountsToggle"]', '传统合并布局查看账号只定位，不改折叠状态或布局');
  calls.length = 0;
  separate = true;
  run();
  check(JSON.stringify(calls) === '["accounts","accountsToggle"]', '传统独立布局可从概况进入账号页');
  calls.length = 0;
  win.__NEXT_UI__ = true;
  run();
  check(calls.join() === 'next-accounts', '新版继续通过原导航进入账号页');
}

// 页面清单没变：书签与首屏选页仍按原来的七页走。
const headTabs = html.match(/var TABS = \[([^\]]*)\];/);
const mainTabs = html.match(/const MAIN_TABS = \[([^\]]*)\];/);
const names = s => s.split(',').map(x => x.trim().replace(/['"]/g, '')).filter(Boolean);
check(headTabs && mainTabs && JSON.stringify(names(headTabs[1])) === JSON.stringify(names(mainTabs[1])),
  'head 的 TABS 与主脚本的 MAIN_TABS 必须一致');
check(names(mainTabs[1]).length === 11 && names(mainTabs[1]).includes('overview') &&
      names(mainTabs[1]).includes('media') && names(mainTabs[1]).includes('api') &&
      names(mainTabs[1]).includes('urnetwork') &&
      !names(mainTabs[1]).includes('models'),
  '主页面清单包含总览、媒体页、接入、URnetwork 且不含内容入口');
check(JSON.stringify(names(mainTabs[1])) === JSON.stringify([
  'overview', 'accounts', 'api', 'gateway', 'analytics', 'tasks', 'agents', 'media', 'urnetwork', 'settings', 'logs'
]), '主页面清单顺序应与工作台菜单一致');

// 侧栏折叠与手机抽屉的入口都在。
check(/function toggleConsoleCollapse\(\)/.test(script), '缺少侧栏折叠');
check(/function setConsoleNavOpen\(open\)/.test(script), '缺少手机端抽屉开关');
check(/onclick="toggleConsoleNav\(\)"/.test(html), '手机端缺少功能菜单按钮');

// ---- 2. 筛选：只改显示，不改批量操作的原始范围 -----------------------

check(/const ACCOUNT_FILTERS = \{query: '', status: '', group: '', errorCode: ''\}/.test(script),
  '账号筛选状态应当是独立的一份');
check(/function accountMatchesFilters\(a\)/.test(script), '缺少账号筛选判定');
check(/function clearAccountFilters\(\)/.test(script), '缺少账号筛选清除');
check(/function accountErrorCode\(a\)/.test(script), '缺少账号错误码提取');
check(/function filteredAccountsForBulk\(\)/.test(script), '缺少筛选结果批量操作范围');
check(/function setAccountErrorFilter\(code\)/.test(script),
  '选择错误码后应自动勾选命中账号');
check(/function deleteAccounts\(btn\)/.test(script), '缺少批量删除入口');
// 启用 / 停用 / 删除 / 导出 共用一套作用域（有勾选按勾选，没勾选按筛选结果），
// 不再有「xx 已选」这种独立按钮。
for(const [id, fn, label] of [
  ['btnBulkEnable', 'setAll', '启用'],
  ['btnBulkDisable', 'setAll', '停用'],
  ['btnBulkDelete', 'deleteAccounts', '删除'],
  ['btnExport', 'exportAccounts', '导出'],
]){
  check(new RegExp('id="' + id + '"[^>]*onclick="' + fn + '\\(').test(html),
    '账号工具栏缺少「' + label + '」按钮或接线错误');
}
for(const gone of ['btnExportSelected', 'btnEnableSelected',
                   'btnDisableSelected', 'btnDeleteSelected',
                   'btnSelectFiltered']){
  check(!html.includes('id="' + gone + '"'),
    '旧的「已选」独立按钮应已移除：' + gone);
}
check(/function acctScopeUids\(\)[\s\S]{0,400}filteredAccountsForBulk/.test(script),
  '批量作用域必须回落到当前筛选结果');
check(/postJSON\('\/accounts\/set-all', \{enabled: enable, uids: scope\.uids\}\)/.test(script),
  '启用/停用必须提交显式 uids，不能退化成全量启停');
check(html.includes('11140 · 账号封禁') && !html.includes('11140 · 风控限制'),
  '11140 必须显示为账号封禁，而不是风控限流');

// 账号筛选作用在渲染的那一份列表上，而 accountsInView()（账号池、禁用汇总、
// 批量操作的输入）不能被筛选改掉。
const renderAccounts = script.slice(script.indexOf('function renderAccounts()'),
                                  script.indexOf('async function loadAccounts()'));
check(/let list = accountsInView\(\)/.test(renderAccounts),
  'renderAccounts 仍要从 accountsInView() 取全量');
check(/list = list\.filter\(accountMatchesFilters\)/.test(renderAccounts),
  '账号筛选应当在渲染前作用于这份列表');
check(!/function accountsInView\(\)[\s\S]{0,400}?ACCOUNT_FILTERS/.test(script),
  'accountsInView 不该被展示筛选污染：批量操作仍按原账号范围执行');

// 空结果与「没有账号」要分得开。
check(/没有符合当前条件的账号/.test(script), '筛选无结果时应有专门提示');
check(/当前.*还没有账号/.test(script), '真正的空账号池应保留原有引导');
check(script.includes('const bodyCode = text.match(/"code"\\s*:\\s*"?(\\d+)"?/i)'),
  '错误码筛选必须优先读上游正文里的 "code" 字段');
check(/ACCOUNT_FILTERS\.errorCode && accountErrorCode\(a\)/.test(script),
  '错误码筛选必须参与账号匹配');
// 批量删除与启停 / 导出共用作用域：有勾选按勾选，没有勾选按当前筛选结果。
check(/ACCOUNT_SELECTED\.clear\(\)/.test(script) &&
      /function deleteAccounts\(btn\)/.test(script) &&
      /const scope = acctScopeUids\(\);/.test(script),
  '批量删除必须走 acctScopeUids() 的作用域（勾选优先，回落筛选结果）');

// 模型筛选：只改渲染，批量勾选按整份目录。
check(/let MODEL_CATALOG_FILTER = ''/.test(script), '缺少模型筛选状态');
const allPick = script.slice(script.indexOf('function allModelPickIds()'),
                            script.indexOf('function updateAvailModelCount()'));
check(/MODELS_DATA/.test(allPick) && !/querySelectorAll\('#modelsTable input\.model-pick'\)/.test(allPick),
  '全选/反选必须按整份目录取 id，不能按当前可见行取（筛选会把行藏掉）');

// 请求列表筛选：关键词 + 结果 / 账号 / 模型 / Key 四个服务端过滤。
check(/const RECENT_FILTERS = \{query: '', outcome: '', account: '', model: '', key: ''\}/.test(script),
  '缺少请求列表筛选状态');
// Search is local, stable and capped even for a large account pool.
{
  const source = html.match(/function quickMatches\(items, query\)\{[\s\S]*?\n\}/)[0];
  const find = new Function(source+'\nreturn quickMatches;')();
  const list = ['beta-a','Alpha','A','apple'].map(label => ({label,keywords:'group one'}));
  assert.deepStrictEqual(find(list,'a').map(x => x.label),['A','Alpha','apple','beta-a']);
  assert.deepStrictEqual(find(list,'GROUP alp').map(x => x.label),['Alpha']);
  assert.strictEqual(find(list,'missing').length,0);
  assert.strictEqual(find(Array(100).fill(list[0]),'a').length,40);
}
// Only aggregate the severity and module. Never reproduce the message.
{
  const source = html.match(/function groupLogAlerts\(entries\)\{[\s\S]*?\n\}/)[0];
  const group = new Function(source+'\nreturn groupLogAlerts;')();
  const groups = group([{level:'INFO',tag:'a'}, {level:'WARN',tag:'a'},
    {level:'ERROR',tag:'a',msg:'private'}, {level:'ERROR',tag:'a'}]);
  assert.deepStrictEqual(groups,[{level:'ERROR',tag:'a',count:2},{level:'WARN',tag:'a',count:1}]);
}
// The overview uses the gateway's aligned buckets, including quiet intervals.
{
  const fn = html.match(/function pulseBuckets\(data\)\{[\s\S]*?\n\}/)[0];
  const bucketize = new Function(fn + '\nreturn pulseBuckets;')();
  const scope = {since:100, until:7400, bucket_seconds:3600};
  const bins = bucketize({...scope, series:[{at:100,requests:2},{at:7300,total_tokens:48,errors:1}]});
  check(bins.length === 3 && bins[1].requests === 0 && bins[0].requests === 2, '从网关日界线起补齐无请求时段');
  check(bins[2].errors === 1 && bins[2].total_tokens === 48, '最后一个不完整时段保留独立指标');
  check(bucketize({...scope,series:[]}).every(b => b.requests === 0), '空序列不伪造请求');
  assert.throws(() => bucketize({...scope,bucket_seconds:0,series:[]}));
}
// Latency summaries only use valid samples from the displayed page.
{
  const cells = {recentTimings:{}, recentMedian:{}, recentP95:{}};
  const source = script.slice(script.indexOf('function renderRecentTimings('), script.indexOf('function renderRecentView('));
  const render = new Function('document', source + '\nreturn renderRecentTimings;')({
    getElementById: id => cells[id],
  });
  render([{ttft_ms:null, elapsed_ms:0}]);
  check(cells.recentTimings.hidden, '没有有效样本时隐藏耗时摘要');
  render(Array.from({length:20}, (_,i) => ({ttft_ms:i*100+50, elapsed_ms:2000-i*100})));
  check(!cells.recentTimings.hidden && cells.recentMedian.textContent === '1.00 s'
    && cells.recentP95.textContent === '1.90 s', '偶数中位数与最近秩 P95');
  render([{ttft_ms:150}, {ttft_ms:0}]);
  check(cells.recentMedian.textContent === '150 ms' && cells.recentP95.textContent === '—', '两项耗时独立处理缺失值');
}
check(/function renderRecentView\(\)/.test(script), '缺少请求列表筛选渲染');
check(/function clearRecentFilters\(\)/.test(script), '缺少请求列表筛选清除');

// 筛选条在三个区块里各有一个。
 ['accountSearchFilter', 'accountStatusFilter', 'accountErrorFilter',
 'acctSelAll',
 'recentSearchFilter', 'recentOutcomeFilter', 'recentAccountFilter',
 'recentModelSelect', 'recentKeySelect',
 'modelCatalogFilter'].forEach(id => {
  check(html.includes('id="' + id + '"'), '缺少筛选控件 #' + id);
});
// 新导航没有 data-console-layout=on；旧布局的隐藏规则不能连带藏掉筛选栏，
// 否则控件不可见但 ACCOUNT_FILTERS 等状态仍会把列表筛空（issue #850）。
check(/html:not\(\[data-console-layout="on"\]\):not\(\[data-ui="next"\]\) \.console-filterbar/.test(html),
  '新导航下筛选栏必须保持可见');
check(!/html:not\(\[data-console-layout="on"\]\) \.console-filterbar\s*\{display:none!important\}/.test(html),
  '旧布局的筛选栏隐藏规则不应误伤新导航');

// 批量作用范围不再跟号池隔离开关走：勾选本身就是明确的选择，没有勾选时按
// 当前筛选结果，两者都与「隔离是否开启」无关。
check(/function acctScopeUids\(\)/.test(script),
  '缺少统一的批量作用范围函数');
check(/function acctSelUids\(\)\{\s*return selectedAccountsForBulk\(\)/.test(script),
  '勾选集合应读 ACCOUNT_SELECTED，不能读 DOM 的 :checked');
check(/acctScopeUids\(\)[\s\S]{0,200}filteredAccountsForBulk\(\)/.test(script),
  '没有勾选时作用范围应是当前筛选结果');
check(!/if\(!POOL_SEPARATION_EFFECTIVE\) return \[\];/.test(script),
  'acctSelUids 不应再受号池隔离开关限制');

// 关闭隔离时隐藏号池工具并清除号池筛选，避免隐藏的筛选条件继续生效。
check(/id="poolToolsGroup"[^>]*\bhidden\b/.test(html),
  '号池工具组应默认隐藏');
check(/group\.hidden = !enabled/.test(script) && /!enabled && POOL_FILTER !== 'all'\) poolFilter\('all'\)/.test(script),
  '号池工具组应跟随隔离状态，关闭时恢复全部号池');
check(!/POOL_SEPARATION_EFFECTIVE/.test(script),
  '号池筛选与批量作用范围不应再依赖隔离开关');
check(/<select id="poolFilterSelect"[^>]*onchange="poolFilter\(this\.value\)"/.test(html),
  '号池筛选应是下拉框，选择后立即生效');
check(/<option value="all">全部号池<\/option>\s*<option value="text">文本号池<\/option>\s*<option value="media">媒体号池<\/option>/.test(html),
  '号池下拉应提供全部 / 文本 / 媒体三项，且默认第一项是全部号池');
check(!/id="pfAll"/.test(html) && !/id="pfText"/.test(html) && !/id="pfMedia"/.test(html),
  '旧的三个号池按钮应已移除');
check(/>移入媒体池</.test(html) && />移入文本池</.test(html),
  '批量按钮应叫「移入媒体池」「移入文本池」');
check(!/勾选移入媒体池/.test(html) && !/勾选移回文本池/.test(html),
  '旧按钮文案应已移除');
check(!/id="batchPoolCount"/.test(html), '「未勾选」计数标签应已移除');

// 勾选列：上游 v2.1.0 用 ACCOUNT_SELECTED 作真源，行内复选框 + 「全选筛选结果」。
check(/class="acct-sel" data-uid="' \+ uidAttr/.test(script),
  '账号行缺少勾选列复选框');
check(/const ACCOUNT_SELECTED = new Set\(\)/.test(script),
  '勾选状态应有独立集合，整表重画后不丢');
check(/function toggleAccountSelection\(box\)/.test(script)
      && /function clearAccountSelection\(\)/.test(script),
  '缺少勾选 / 清空勾选的状态回写函数');
// 全选只在表头有一个复选框，不再有独立的「全选筛选结果」按钮。
check(/id="acctSelAll"[^>]*onchange="toggleAcctSelAll\(this\)"/.test(html),
  '表头缺少全选勾选框');
check(!/id="btnSelectFiltered"/.test(html),
  '「全选筛选结果」独立按钮应已移除（全选只在表头复选框）');
const accountToolbar = html.slice(html.indexOf('id="accountToolbar"'), html.indexOf('<div id="accounts">'));
const advancedToolsAt = accountToolbar.indexOf('id="acctAdvancedTools"');
check(advancedToolsAt > 0 && ['scanDesktop(this)', 'openActivityHistory()', 'openImport()',
  'exportAccounts(this)', 'testAccounts(this)'].every(handler => {
    const at = accountToolbar.indexOf('onclick="' + handler + '"');
    return at >= 0 && at < advancedToolsAt;
  }), '扫描、签到记录、导入导出和测试应直接显示在账号工具栏');
check(!/nextbAccountBulkBar|nextb-row-more|next-disabled-empty/.test(html),
  '账号页应保留原工具栏、行内操作及完整的当前禁用区');
check(/id="btnAcctMore"[^>]*aria-controls="acctAdvancedTools"/.test(html),
  '收起后的账号操作应仍有可访问的展开入口');

const settingsPage = html.slice(html.indexOf('<div id="pageSettings"'), html.indexOf('<div id="pageApi"'));
check(settingsPage.includes('id="settingsSearch"'), '设置页缺少跨组搜索入口');
for(const [group, stateId] of [['model', 'setModelAliasesEnabledState'], ['api', 'setWebGatewayState']]){
  const section = [...settingsPage.matchAll(/<section\b[^>]*>[\s\S]*?<\/section>/g)]
    .map(match => match[0]).find(text => text.includes('id="' + stateId + '"'));
  check(section && section.split('>')[0].includes('data-settings-group="' + group + '"'),
    '设置项 ' + stateId + ' 应通过明确的属性归到 ' + group);
}
check(settingsPage.indexOf('id="keyList"') < 0 && settingsPage.indexOf('id="apiKeyExamples"') < 0,
  '模型调用 Key 不应继续留在设置页');

// ---- 3. 概览：用已有数据，不发新请求，也不冒充时间序列 ---------------

check(/function renderConsoleInsights\(rows, accts\)/.test(script), '缺少概览附加图渲染');
check(/function renderConsoleAccountHealth\(accts\)/.test(script), '缺少账号健康度渲染');
check(/function renderConsoleUsageChart\(rows\)/.test(script), '缺少 Token 分布图渲染');

// 健康度必须复用账号的统一过滤函数，不能再写一份区域过滤（两处会漂开）。
const health = script.slice(script.indexOf('function renderConsoleAccountHealth('),
                            script.indexOf('function renderConsoleUsageChart('));
check(/accountsInView\(\)/.test(health), '健康度应复用 accountsInView()');
check(!/\.filter\(a => !a\.realm \|\| a\.realm ===/.test(health),
  '健康度不该自己再写一份区域过滤表达式');

// 全页只允许存在一处区域过滤表达式（账号卡片与禁用汇总共用）。
const realmFilters = script.match(/\.filter\(a => !a\.realm \|\| a\.realm ===/g) || [];
check(realmFilters.length === 1,
  '区域过滤表达式应当只有一处，实得 ' + realmFilters.length + ' 处');

// 概览图不新增请求，也不把当前页说成趋势。
check(/当前页.*非时间序列|非时间序列/.test(script), '概览图应标明它不是时间序列');
const insight = script.slice(script.indexOf('function renderConsoleInsights('),
                            script.indexOf('/* ------------------------------- dashboard'));
check(!/getJSON\(|api\(|fetch\(/.test(insight),
  '概览图只能读已加载的数据，不该自己发请求');

// 用量索引的状态轮询独立于设置表单，避免覆盖尚未保存的开关。
const usageIndex = script.slice(script.indexOf('function usageIndexBytes('),
                                script.indexOf('async function saveUsageDb('));
check(usageIndex.includes("getJSON('/settings/usage-index', POLL_READ)"),
  '用量索引轮询应使用支持缓存校验的独立状态接口');
check(!usageIndex.includes('.checked =') && !usageIndex.includes('loadSettings('),
  '轮询不能重写设置');
check(usageIndex.includes('IntersectionObserver') && usageIndex.includes('!document.hidden'),
  '离开可见区域或切换标签页时暂停轮询');
const fmtIndexBytes = new Function(usageIndex.slice(0, usageIndex.indexOf('function renderUsageIndex(')) +
  ';return usageIndexBytes;')();
check(fmtIndexBytes(0) === '—' && fmtIndexBytes(2048) === '2.0 KiB' &&
  fmtIndexBytes(1572864) === '1.5 MiB', '用量存储空间单位换算');

const conversionView = new Function(usageIndex.slice(usageIndex.indexOf('function conversionView('),
  usageIndex.indexOf('const showUsageIndex =')) + ';return conversionView;')();
check(conversionView({phase:'backup', done:256, size:1024}).percent === 25,
  '按已处理字节计算当前阶段进度');
check(conversionView({phase:'index', done:100, size:100}).percent < 100 &&
  conversionView({phase:'verify', done:100, size:100}).percent === null,
  '未提交前不能提前提示完成');
check(conversionView({phase:'complete', skipped:0}).percent === 100 &&
  conversionView({phase:'complete', skipped:2}).warning, '提交后显示完成及跳过提醒');
check(['retry','offline'].every(phase => {
  const state = conversionView({phase});
  return state.warning && !state.complete && state.percent === null;
}), '网络中断、转换失败与已完成状态必须区分');

const wizardDialog = html.slice(html.indexOf('<dialog id="gatewayWizard"'),
                                html.indexOf('</dialog>', html.indexOf('<dialog id="gatewayWizard"')));
check(!html.includes('<dialog id="goCoreNoticeDialog"') &&
      !html.includes('<dialog id="usageUpgrade"'), '三个启动升级弹窗已合并为单一向导');
check(wizardDialog.includes('id="gwChoosePython"') &&
      wizardDialog.includes('id="gwChooseGo"') &&
      wizardDialog.includes('id="gwKeepJsonl"') &&
      wizardDialog.includes('id="gwConvertPython"'), '统一向导包含内核选择与存储转换操作');
check(script.includes('if(PANEL_READY) window.gatewayWizard?.configure(data, !!opts?.deferSecondary);'),
      '登录后只通过统一向导入口检查升级与内核状态');

console.log('console shell assertions passed (' + checks + ' checks)');
