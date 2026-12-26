/* 狼迹 · 只狼云存档观测台 — 前端渲染与交互 */
(function () {
  'use strict';

  var DATA = window.__SEKIRO_DATA__ || null;
  var IS_HTTP = location.protocol === 'http:' || location.protocol === 'https:';
  var THEME_KEY = 'sekiro-atlas-theme';
  var reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  var state = {
    data: DATA,
    imported: [],
    currentId: null,
    slotIndex: 0,
    filter: 'all'
  };

  var $ = function (sel, root) { return (root || document).querySelector(sel); };
  var view = $('#view');
  var toastEl = $('#toast');
  var toastTimer = null;

  function esc(v) {
    return String(v == null ? '' : v).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function num(n) { return Number(n || 0).toLocaleString('en-US'); }
  function fmtInt(n) { return String(Math.round(Number(n) || 0)).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
  function mb(bytes) { return (Number(bytes || 0) / 1048576).toFixed(2) + ' MB'; }
  function firstChar(s) { var a = Array.from(String(s || '').trim()); return a[0] || '?'; }

  function allSaves() { return state.imported.concat(state.data ? state.data.saves : []); }
  function currentSave() {
    var list = allSaves();
    return list.filter(function (s) { return s.id === state.currentId; })[0] || list[0] || null;
  }
  function activeSlots(save) { return ((save && save.slots) || []).filter(function (s) { return s && s.active; }); }
  function currentSlot(save) {
    var slots = activeSlots(save);
    if (!slots.length) return null;
    if (state.slotIndex >= slots.length) state.slotIndex = 0;
    return slots[state.slotIndex];
  }
  function personaOf(save) {
    if (save.isImported) return '临时导入';
    return save.persona || '未登录账号';
  }

  function showToast(msg) {
    toastEl.textContent = msg;
    toastEl.classList.add('is-on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { toastEl.classList.remove('is-on'); }, 3200);
  }

  /* ---------- 数字滚动 ---------- */
  function countUp(el, target, animate) {
    target = Number(target) || 0;
    if (!el) return;
    if (!animate || reduceMotion || target <= 0) { el.textContent = fmtInt(target); return; }
    var dur = 720, t0 = null, landed = false;
    el.textContent = '0';
    function land() {
      if (landed) return;
      landed = true;
      el.textContent = fmtInt(target);
    }
    function frame(ts) {
      if (landed) return;
      if (t0 === null) t0 = ts;
      var p = Math.min(1, (ts - t0) / dur);
      var eased = 1 - Math.pow(1 - p, 3);
      el.textContent = fmtInt(Math.round(target * eased));
      if (p < 1) requestAnimationFrame(frame);
      else landed = true;
    }
    requestAnimationFrame(frame);
    // rAF 在后台页或被节流时兜底，保证最终一定停在真实数值
    setTimeout(land, dur + 160);
  }
  function runCountUps(root, animate) {
    var nodes = root.querySelectorAll('[data-count]');
    for (var i = 0; i < nodes.length; i++) {
      countUp(nodes[i], nodes[i].getAttribute('data-count'), animate);
    }
  }

  /* ---------- 文案：由进度决定的判断句 ---------- */
  function headlineFor(n, total) {
    if (n <= 0) return '第一刀，还没落下。';
    if (n <= 3) return '苇名的路，才走了一小段。';
    if (n <= 8) return '苇名，已经走过一半。';
    if (n < total - 2) return '长夜将尽，只余几场死斗。';
    if (n < total) return '只差最后一刀。';
    return '斩尽苇名，刀已归鞘。';
  }

  /* ---------- 侧栏 ---------- */
  function renderSidebar() {
    var saves = allSaves();
    var list = $('#accountList');
    $('#accountCount').textContent = saves.length + ' 个账号';

    list.innerHTML = saves.map(function (s) {
      var slots = activeSlots(s);
      var best = slots.reduce(function (m, x) { return Math.max(m, x.bossDefeated || 0); }, 0);
      var total = slots.length ? (slots[0].bossTotal || 15) : 15;
      var selected = currentSave() && currentSave().id === s.id;
      var badge = '';
      if (s.isImported) badge = '<span class="badge-cloud badge-temp">临时</span>';
      else if (s.isCloud) badge = '<span class="badge-cloud">云</span>';
      var name = personaOf(s);
      var sub = s.isImported ? (s.fileName || '拖入的存档') : (s.steamId64 || '—');
      return '' +
        '<li>' +
          '<button type="button" class="account" data-action="select-save" data-id="' + esc(s.id) + '"' +
            (selected ? ' aria-current="true"' : '') +
            ' aria-label="' + esc(name + '，' + sub + '，已击败 ' + best + ' / ' + total + ' 位首领') + '">' +
            '<span class="avatar" aria-hidden="true">' + esc(s.isImported ? '临' : firstChar(name === '未登录账号' ? '未' : name)) + '</span>' +
            '<span class="account-main">' +
              '<span class="account-name">' + esc(name) + '</span>' +
              '<span class="account-id">' + esc(sub) + '</span>' +
            '</span>' +
            '<span class="account-side">' + badge +
              '<span class="account-score">' + best + '<small>/' + total + '</small></span>' +
            '</span>' +
          '</button>' +
        '</li>';
    }).join('');

    renderCloudMini();
    var cur = currentSave();
    $('#crumbCurrent').textContent = cur ? personaOf(cur) : '—';
  }

  function renderCloudMini() {
    var box = $('#cloudMini');
    var steam = state.data.steam || {};
    var cloud = steam.cloud;
    var html = '';
    var dot = function (cls) { return '<span class="status-dot ' + cls + '" aria-hidden="true"></span>'; };

    if (!steam.found) {
      html = '<div class="mini-status">' + dot('is-warn') + '未找到 Steam</div>';
    } else if (!cloud) {
      html = '<div class="mini-status">' + dot('is-warn') + '未发现只狼云缓存</div>';
    } else {
      var files = cloud.files || [];
      var synced = files.filter(function (f) { return /S0000\.sl2$/i.test(f.remotePath); })[0];
      var matched = synced && synced.match === true;
      var statusText, dotCls;
      if (matched) { statusText = '云存档已识别'; dotCls = 'is-ok'; }
      else if (synced && synced.localExists) { statusText = '云存档待核对'; dotCls = 'is-warn'; }
      else if (synced) { statusText = '云端有记录 · 本机无文件'; dotCls = 'is-warn'; }
      else { statusText = '云缓存里没有只狼存档'; dotCls = 'is-warn'; }
      html = '<div class="mini-status">' + dot(dotCls) + statusText + '</div>' +
        '<dl class="mini-rows">' +
          '<div><dt>账号</dt><dd>' + esc(cloud.accountId) + '</dd></div>' +
          (synced ? '<div><dt>大小</dt><dd>' + mb(synced.size) + '</dd></div>' : '') +
          (synced && synced.localtimeText ? '<div><dt>云端时间</dt><dd>' + esc(synced.localtimeText) + '</dd></div>' : '') +
        '</dl>';
    }
    box.innerHTML = html;
  }

  /* ---------- 全收集清单：流派招式 / 义手忍具 / 技能 / 佛珠 / 葫芦种子 / 鬼佛 ---------- */
  var ICON_CHECK_SM = '<svg viewBox="0 0 20 20" width="11" height="11" aria-hidden="true"><path d="M4.6 10.4l3.5 3.5 7.3-7.8" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  function collectChip(item, stateText, extra) {
    var on = !!item.obtained;
    var tip = [];
    if (stateText) tip.push(stateText);
    if (item.name) tip.push(item.name);
    if (item.nameEn) tip.push(item.nameEn);
    if (item.kind) tip.push(item.kind);
    if (item.id) tip.push(item.id);
    if (extra) tip.push(extra);
    return '<span class="citem' + (on ? ' is-on' : '') + '" title="' + esc(tip.join(' · ')) + '">' +
      '<span class="cmark" aria-hidden="true">' + (on ? ICON_CHECK_SM : '') + '</span>' +
      '<span class="cname">' + esc(item.name) + '</span>' +
      (item.nameEn ? '<span class="cen">' + esc(item.nameEn) + '</span>' : '') +
    '</span>';
  }

  function collectRow(g, stateText) {
    var full = g.total > 0 && g.owned >= g.total;
    return '<div class="crow' + (full ? ' is-full' : '') + '">' +
      '<div class="crow-label">' +
        '<span class="crow-name">' + esc(g.name) + '</span>' +
        '<span class="crow-en">' + esc(g.nameEn) + '</span>' +
        '<span class="crow-count">' + g.owned + ' / ' + g.total + '</span>' +
      '</div>' +
      '<div class="cgrid crow-items">' + g.items.map(function (it) { return collectChip(it, stateText); }).join('') + '</div>' +
    '</div>';
  }

  function renderCollection(slot) {
    var c = slot && slot.collection;
    if (!c || !c.totals) return '';
    var t = c.totals;
    var parts = t.parts || [];
    var isNg = !!(slot.cycle && slot.cycle.isNgPlus);

    function pctOf(a, b) { return b > 0 ? Math.round(a / b * 100) : 0; }

    function overview(p) {
      var pct = pctOf(p.owned, p.total);
      var full = p.total > 0 && p.owned >= p.total;
      return '<div class="c-ov' + (full ? ' is-full' : '') + '">' +
        '<span class="c-ov-k">' + esc(p.name + (isNg && p.key === 'idols' ? ' · 本周目' : '')) + '</span>' +
        '<span class="c-ov-v"><strong>' + p.owned + '</strong><span>/ ' + p.total + '</span></span>' +
        '<span class="c-ov-bar" aria-hidden="true"><i style="width:' + pct + '%"></i></span>' +
      '</div>';
    }

    function blockHead(zh, en, owned, total, note) {
      var full = total > 0 && owned >= total;
      return '<header class="area-head cblock-head">' +
        '<h3>' + esc(zh) + '</h3>' +
        '<span class="area-en">' + esc(en) + '</span>' +
        '<span class="area-line" aria-hidden="true"></span>' +
        (note ? '<span class="cblock-note">' + note + '</span>' : '') +
        '<span class="area-count' + (full ? ' is-complete' : '') + '">' + owned + ' / ' + total + '</span>' +
      '</header>';
    }

    /* 流派招式 */
    var arts = c.combatArts;
    var artsHtml = '<article class="cblock">' +
      blockHead('流派招式', 'COMBAT ARTS', arts.owned, arts.total) +
      '<div class="cgrid">' + arts.items.map(function (it) {
        return collectChip(it, it.obtained ? '已习得' : '未习得');
      }).join('') + '</div>' +
    '</article>';

    /* 义手忍具：每棵忍具树一行，基础忍具在前，强化按改造顺序 */
    var prost = c.prosthetics;
    var prostHtml = '<article class="cblock">' +
      blockHead('义手忍具', 'PROSTHETIC TOOLS', prost.owned, prost.total) +
      '<div class="crows">' + prost.groups.map(function (g) { return collectRow(g, null); }).join('') + '</div>' +
    '</article>';

    /* 技能：技能树各流派 + 特殊习得 */
    var skills = c.skills;
    var skillsHtml = '<article class="cblock">' +
      blockHead('技能', 'SKILLS', skills.owned, skills.total) +
      '<div class="crows">' + skills.groups.map(function (g) { return collectRow(g, null); }).join('') + '</div>' +
    '</article>';

    /* 佛珠：40 颗点阵 + 10 条项链 */
    var beads = c.beads;
    var beadGroups = '';
    var per = beads.beadsPerNecklace || 4;
    for (var bg = 0; bg < beads.necklaceTotal; bg++) {
      var pips = '';
      for (var pi = 0; pi < per; pi++) {
        var idx = bg * per + pi;
        pips += '<span class="bead' + (idx < beads.beadsEarned ? ' is-on' : '') + '"></span>';
      }
      beadGroups += '<span class="beadgroup' + (bg < beads.necklaceOwned ? ' is-full' : '') + '">' + pips + '</span>';
    }
    var beadNote = '项链 ' + beads.necklaceOwned + ' / ' + beads.necklaceTotal +
      ' · 手中佛珠 ' + beads.beadHeld + ' 颗 · 每 ' + per + ' 颗合 1 条项链';
    var beadsHtml = '<article class="cblock">' +
      blockHead('佛珠', 'PRAYER BEADS', beads.beadsEarned, beads.beadsTotal, esc(beadNote)) +
      '<div class="beadbar" role="img" aria-label="已获得佛珠 ' + beads.beadsEarned + ' / ' + beads.beadsTotal + ' 颗">' + beadGroups + '</div>' +
      '<div class="cgrid">' + beads.necklaces.map(function (n) {
        return collectChip(n, n.obtained ? '已合成' : '未合成');
      }).join('') + '</div>' +
    '</article>';

    /* 葫芦种子：9 颗，按流程顺序 */
    var seeds = c.gourdSeeds;
    var seedsHtml = '<article class="cblock">' +
      blockHead('葫芦种子', 'GOURD SEEDS', seeds.owned, seeds.total) +
      '<div class="cgrid cgrid-wide">' + seeds.items.map(function (s, si) {
        var tip = '第 ' + (si + 1) + ' 颗 · 事件 flag ' + s.flag + ' · ' + s.source;
        return '<span class="citem' + (s.obtained ? ' is-on' : '') + '" title="' + esc(tip) + '">' +
          '<span class="cmark" aria-hidden="true">' + (s.obtained ? ICON_CHECK_SM : '') + '</span>' +
          '<span class="cname">' + esc(s.location) + '</span>' +
          '<span class="cen">' + esc(s.source) + '</span>' +
        '</span>';
      }).join('') + '</div>' +
    '</article>';

    /* 鬼佛：按区域顺序分组 */
    var idols = c.idols;
    var idolsHtml = '<article class="cblock">' +
      blockHead('鬼佛', "SCULPTOR'S IDOLS", idols.owned, idols.total, isNg ? '本周目' : '') +
      '<div class="crows">' + idols.groups.map(function (g) { return collectRow(g, null); }).join('') + '</div>' +
    '</article>';

    return '<section class="collect" aria-labelledby="collectTitle">' +
      '<div class="section-head">' +
        '<div class="section-title"><h2 id="collectTitle">全收集清单</h2><span class="section-en">COLLECTION</span></div>' +
        '<span class="g-summary">' + (isNg ? '跨周目累计 ' : '已记下 ') + t.owned + ' / ' + t.total + ' 项</span>' +
      '</div>' +
      '<div class="c-overview">' + parts.map(overview).join('') + '</div>' +
      '<div class="c-blocks">' + artsHtml + prostHtml + skillsHtml + beadsHtml + seedsHtml + idolsHtml + '</div>' +
    '</section>';
  }

  /* ---------- 周目：本周目进度 vs 往周目痕迹 ---------- */
  function renderCycle(slot) {
    var c = slot && slot.cycle;
    if (!c) return '';
    var isNg = !!c.isNgPlus;
    var ends = c.endings || [];
    var anyEnd = ends.some(function (e) { return e.achieved; });
    if (!isNg && !anyEnd) return '';

    var endingsHtml = ends.map(function (e) {
      return '<span class="cycle-ending' + (e.achieved ? ' is-on' : '') + '" title="事件 flag ' + e.flag + (e.achieved ? ' · 已达成' : ' · 未达成') + '">' +
        '<span class="cmark" aria-hidden="true">' + (e.achieved ? ICON_CHECK_SM : '') + '</span>' +
        '<span>' + esc(e.name) + '</span>' +
        '<small>' + esc(e.nameEn) + '</small>' +
      '</span>';
    }).join('');

    var thisCycleCard = '<div class="cycle-card">' +
      '<span class="cycle-k">' + (isNg ? '本周目进度' : '本周目') + '</span>' +
      '<div class="cycle-v"><span>主线首领</span><strong>' + (c.bossDefeated || 0) + '</strong><span>/ ' + (c.bossTotal || 15) + '</span></div>' +
      '<p class="cycle-n">精英头目 ' + (c.miniDefeated || 0) + ' / ' + (c.miniTotal || 36) + ' · 鬼佛 ' + (c.idolsOwned || 0) + ' / ' + (c.idolsTotal || 55) + '</p>' +
    '</div>';

    var endingsCard = '<div class="cycle-card">' +
      '<span class="cycle-k">' + (isNg ? '已达成结局 · 跨周目保留' : '已达成结局') + '</span>' +
      '<div class="cycle-endings">' + endingsHtml + '</div>' +
      (anyEnd ? '' : '<p class="cycle-n">没有记录到通关结局。</p>') +
    '</div>';

    var carryCard = '<div class="cycle-card">' +
      '<span class="cycle-k">' + (isNg ? '跨周目累计' : '累计') + '</span>' +
      '<div class="cycle-v"><span>攻击力</span><strong>' + num(c.attackPower || 0) + '</strong><span>· 阵亡 ' + num(c.deaths || 0) + ' 次</span></div>' +
      '<p class="cycle-n">收集 ' + (c.carryOwned || 0) + ' / ' + (c.carryTotal || 144) + '（招式 / 忍具 / 技能 / 佛珠 / 种子，跨周目保留）</p>' +
    '</div>';

    var note = isNg
      ? '只狼进入下一周目时会把首领、精英与鬼佛的状态重置，存档里只保留<b>本周目</b>的击败记录，所以图鉴进度从 0 重新累计。往周目能确认的只有已达成的结局、攻击力、阵亡与收集品，没法逐位还原前几周目打过哪些首领；想对照前面的周目，只能用当时的旧存档备份再拖进来。'
      : '已达成结局后即使还在本周目继续游玩，也会保留在这里；进入下一周目后，这里会继续显示结局与跨周目成长。';

    return '<section class="cycle" aria-labelledby="cycleTitle">' +
      '<div class="section-head">' +
        '<div class="section-title"><h2 id="cycleTitle">周目</h2><span class="section-en">PLAYTHROUGH</span></div>' +
        '<span class="cycle-now">' + esc(c.cycleText || '一周目') + '</span>' +
      '</div>' +
      '<div class="cycle-grid">' + thisCycleCard + endingsCard + carryCard + '</div>' +
      '<p class="cycle-note">' + note + '</p>' +
    '</section>';
  }

  function headlineForCycle(n, total) {
    if (n <= 0) return '新的一周目，刀还没出鞘。';
    if (n <= 3) return '这一周目，才刚起步。';
    if (n <= 8) return '这一周目，已经走过一半。';
    if (n < total - 2) return '这一周目，长夜将尽。';
    if (n < total) return '这一周目，只差最后一刀。';
    return '这一周目，刀已归鞘。';
  }

  /* ---------- 主视图 ---------- */
  var ICON_CHECK = '<svg viewBox="0 0 20 20" width="14" height="14" aria-hidden="true"><path d="M4.6 10.4l3.5 3.5 7.3-7.8" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  var ICON_DOT = '<svg viewBox="0 0 20 20" width="12" height="12" aria-hidden="true"><circle cx="10" cy="10" r="2.6" fill="currentColor"/></svg>';

  function renderView(animate) {
    view.classList.toggle('is-intro', !!animate);

    var save = currentSave();
    if (!save) {
      view.innerHTML = '<div class="empty empty-first">' +
        '<h2>还没有找到只狼存档</h2>' +
        '<p>这台电脑的 <span class="mono">%APPDATA%\\Sekiro</span> 里没有存档，Steam 云缓存里也没有记录。也可以把 <span class="mono">S0000.sl2</span> 直接拖进窗口解析。</p>' +
      '</div>';
      return;
    }
    if (!activeSlots(save).length) {
      view.innerHTML = '<div class="empty">这个文件里没有可读取的角色槽位。</div>';
      return;
    }

    var slots = activeSlots(save);
    var slot = currentSlot(save);
    var n = slot.bossDefeated || 0;
    var total = slot.bossTotal || 15;
    var miniDone = slot.miniDefeated || 0;
    var miniTotal = slot.miniTotal || 36;
    var deaths = slot.deaths || 0;
    var isNg = (slot.ngPlus || 0) > 0;
    var cycleTag = isNg ? '本周目' : '';

    var isTemp = !!save.isImported;
    var eyebrowCls = isTemp ? ' is-temp' : (save.isCloud ? '' : ' is-local');
    var eyebrowTxt = isTemp ? '临时导入' : (save.isCloud ? '当前云同步存档' : '本机存档');

    var slotTabs = '';
    if (slots.length > 1) {
      slotTabs = '<div class="slot-tabs" role="group" aria-label="选择角色槽位">' + slots.map(function (s, i) {
        return '<button type="button" class="slot-tab" data-action="select-slot" data-index="' + i + '" aria-pressed="' + (i === state.slotIndex) + '">槽位 ' + (s.index + 1) + ' · ' + esc(s.playTimeText) + '</button>';
      }).join('') + '</div>';
    }

    var ticks = '';
    for (var t = 0; t < total; t++) {
      ticks += '<span class="tick' + (t < n ? ' on' : '') + '" style="--i:' + t + '"></span>';
    }

    var hero = '' +
      '<section class="hero" aria-labelledby="heroTitle">' +
        '<div class="hero-copy">' +
          '<p class="eyebrow' + eyebrowCls + '"><span class="dot" aria-hidden="true"></span>' + eyebrowTxt + ' · 槽位 ' + (slot.index + 1) + '</p>' +
          '<h1 id="heroTitle">' + esc(isNg ? headlineForCycle(n, total) : headlineFor(n, total)) + '</h1>' +
          '<p class="hero-sub">' +
            '<span>' + esc(slot.cycleText || '一周目') + '</span><span class="sep" aria-hidden="true"></span>' +
            '<span>停在 <strong>' + esc(slot.place || '未知地点') + '</strong></span><span class="sep" aria-hidden="true"></span>' +
            '<span>上次存档 ' + esc(slot.saveTimeText || save.modifiedText || '未知') + '</span>' +
          '</p>' +
          slotTabs +
        '</div>' +
        '<div class="hero-score">' +
          '<div class="score-label">主线首领 · ' + (isNg ? '本周目已击败' : '已击败') + '</div>' +
          '<div class="score-num">' +
            '<span class="big" data-count="' + n + '">' + n + '</span>' +
            '<span class="slash">/</span>' +
            '<span class="total">' + total + '</span>' +
          '</div>' +
          '<div class="tickbar" role="img" aria-label="' + (isNg ? '本周目' : '') + '已击败 ' + n + ' / ' + total + ' 位主线首领">' + ticks + '</div>' +
          '<div class="score-minis">' +
            '<p class="score-mini"><span class="k">精英头目' + (isNg ? ' · 本周目' : '') + '</span><span class="v"><strong data-count="' + miniDone + '">' + miniDone + '</strong><span class="of">/ ' + miniTotal + '</span></span></p>' +
            '<p class="score-mini"><span class="k">累计阵亡</span><span class="v"><strong data-count="' + deaths + '">' + num(deaths) + '</strong><span class="of">次</span></span></p>' +
          '</div>' +
        '</div>' +
      '</section>';

    /* 属性卡 */
    var stats = [
      { k: '体力', v: num(slot.hpMax), count: slot.hpMax, n: slot.hp < slot.hpMax ? '当前 ' + num(slot.hp) : '' },
      { k: '攻击力', v: num(slot.attackPower), count: slot.attackPower },
      { k: '架势', v: num(slot.postureMax), count: slot.postureMax, n: slot.posture < slot.postureMax ? '当前 ' + num(slot.posture) : '' },
      { k: '纸人上限', v: num(slot.maxEmblems), count: slot.maxEmblems },
      { k: '持有金钱', v: num(slot.sen), count: slot.sen },
      { k: '游戏时长', v: slot.playTimeText || '—', text: true }
    ];
    var statsHtml = '<section class="stats" aria-label="角色属性">' + stats.map(function (s, i) {
      var cnt = (s.count != null && !s.text) ? ' data-count="' + s.count + '"' : '';
      return '<div class="stat' + (s.text ? ' is-text' : '') + '" style="--i:' + i + '">' +
        '<span class="stat-k">' + s.k + '</span>' +
        '<span class="stat-v"' + cnt + '>' + esc(s.v) + '</span>' +
        (s.n ? '<span class="stat-n">' + esc(s.n) + '</span>' : '') +
      '</div>';
    }).join('') + '</section>';

    /* 周目：二周目及以后分开显示本周目进度与往周目保留的数据 */
    var cycleHtml = renderCycle(slot);

    /* 全收集清单：流派招式 / 义手忍具 / 技能 / 佛珠 / 葫芦种子 / 鬼佛 */
    var collectionHtml = renderCollection(slot);

    /* 头目图鉴：主线首领与精英头目混排，按流程时间顺序；三年前单独分隔 */
    var all = (slot.bosses || []).concat(slot.minibosses || []).slice().sort(function (a, b) {
      return (a.order || 0) - (b.order || 0);
    });
    var countedAll = all.filter(function (b) { return b.counted; });
    var doneAll = countedAll.filter(function (b) { return b.defeated; }).length;
    var openAll = countedAll.length - doneAll;
    var f = state.filter;

    function visibleBoss(b) {
      if (f === 'all') return true;
      if (f === 'beaten') return b.counted && b.defeated;
      return b.counted && !b.defeated;
    }

    var groups = [];
    var gmap = {};
    var tracker = (state.data && state.data.tracker) || {};
    var trackerDeaths = tracker.bossDeaths || {};
    var trackerBossSum = 0;
    Object.keys(trackerDeaths).forEach(function (k) { trackerBossSum += Number(trackerDeaths[k]) || 0; });
    all.forEach(function (b) {
      var gid = b.group || ('area-' + b.area);
      var g = gmap[gid];
      if (!g) {
        g = gmap[gid] = {
          id: gid,
          name: b.groupName || '',
          nameEn: b.groupNameEn || '',
          era: b.era || 'main',
          items: []
        };
        groups.push(g);
      }
      g.items.push(b);
    });

    var groupIndex = 0;
    function renderGroup(g) {
      var visible = g.items.filter(visibleBoss);
      if (!visible.length) return '';
      var cAll = g.items.filter(function (b) { return b.counted; });
      var cDone = cAll.filter(function (b) { return b.defeated; }).length;
      var complete = cAll.length > 0 && cDone === cAll.length;
      var countTxt = cAll.length ? (cDone + ' / ' + cAll.length) : '序章';

      var cards = visible.map(function (b, vi) {
        var cls = 'boss';
        var mark = '';
        var tag = '';
        if (!b.counted) {
          cls += ' is-special';
          mark = ICON_DOT;
          tag = '序章';
        } else if (b.defeated) {
          cls += ' is-beaten';
          mark = ICON_CHECK;
          tag = '已击败';
        } else {
          tag = '未击败';
        }
        var kindTxt = b.kind === 'boss' ? '首领' : '精英';
        var bossKey = String((b.flagIds || [])[0] || '');
        var modDeaths = Number(trackerDeaths[bossKey] || 0);
        var flagTitle = '事件 flag ' + esc((b.flagIds || []).filter(Boolean).join(' / ')) + (b.note ? ' · ' + esc(b.note) : '');
        return '<article class="' + cls + '" style="--i:' + Math.min(vi, 10) + '" title="' + flagTitle + '">' +
          '<span class="boss-mark" aria-hidden="true">' + mark + '</span>' +
          '<div class="boss-main">' +
            '<span class="boss-name">' + esc(b.name) + '</span>' +
            '<span class="boss-en">' + esc(b.nameEn) + '</span>' +
          '</div>' +
          '<div class="boss-side">' +
            '<span class="boss-tag">' + tag + '</span>' +
            '<span class="boss-kind">' + kindTxt + '</span>' +
            (modDeaths > 0 ? '<span class="boss-deaths" title="来自 Mod 记录：本机累计被该首领击败 ' + modDeaths + ' 次（全部角色，不含再战 / 连战）">阵亡 ×' + modDeaths + '</span>' : '') +
          '</div>' +
        '</article>';
      }).join('');

      var a = Math.min(groupIndex++, 10);
      return '<section class="area" style="--a:' + a + '" aria-label="' + esc(g.name) + '">' +
        '<header class="area-head">' +
          '<h3>' + esc(g.name) + '</h3>' +
          '<span class="area-en">' + esc(g.nameEn) + '</span>' +
          '<span class="area-line" aria-hidden="true"></span>' +
          '<span class="area-count' + (complete ? ' is-complete' : '') + '">' + countTxt + '</span>' +
        '</header>' +
        '<div class="boss-grid">' + cards + '</div>' +
      '</section>';
    }

    var mainGroups = groups.filter(function (g) { return g.era !== 'memory'; });
    var memoryGroups = groups.filter(function (g) { return g.era === 'memory'; });
    var mainHtml = mainGroups.map(renderGroup).join('');
    var memoryHtml = memoryGroups.map(renderGroup).join('');
    var groupsHtml = mainHtml;
    if (memoryHtml) {
      groupsHtml += '<div class="era-sep" role="heading" aria-level="3">' +
        '<span class="era-zh">三年前</span>' +
        '<span class="era-en">THREE YEARS AGO</span>' +
      '</div>' + memoryHtml;
    }
    if (!mainHtml && !memoryHtml) {
      var emptyTxt = f === 'beaten'
        ? '还没有击败任何头目。'
        : (f === 'open' ? '全部头目都已击败。' : '没有可显示的记录。');
      groupsHtml = '<div class="empty">' + emptyTxt + '</div>';
    }

    var trackerPill = '';
    if (tracker.available) {
      trackerPill = trackerBossSum > 0
        ? '<span class="tracker-pill is-on" title="由 Mod 记录的本机首领阵亡（全部角色，不含再战 / 连战），最近更新 ' + esc(tracker.updatedAtText || '—') + '"><span class="dot" aria-hidden="true"></span>Mod 记录 · 阵亡 ' + trackerBossSum + '</span>'
        : '<span class="tracker-pill" title="Mod 日志已就绪，还没有记录到被首领击败；最近更新 ' + esc(tracker.updatedAtText || '—') + '"><span class="dot" aria-hidden="true"></span>Mod 已加载</span>';
    }

    var bossesHtml = '' +
      '<section class="bosses" aria-labelledby="bossTitle">' +
        '<div class="section-head">' +
          '<div class="boss-heading">' +
            '<h2 id="bossTitle">头目图鉴</h2>' +
            (isNg ? '<span class="cycle-inline">第 ' + ((slot.ngPlus || 0) + 1) + ' 周目 · 本周目记录</span>' : '') +
          '</div>' +
          '<div class="boss-tools">' +
            trackerPill +
            '<div class="segmented" role="group" aria-label="筛选头目">' +
              '<button type="button" class="seg-btn" data-action="filter" data-filter="all" aria-pressed="' + (f === 'all') + '">全部 <span class="n">' + countedAll.length + '</span></button>' +
              '<button type="button" class="seg-btn" data-action="filter" data-filter="beaten" aria-pressed="' + (f === 'beaten') + '">已击败 <span class="n">' + doneAll + '</span></button>' +
              '<button type="button" class="seg-btn" data-action="filter" data-filter="open" aria-pressed="' + (f === 'open') + '">未击败 <span class="n">' + openAll + '</span></button>' +
            '</div>' +
          '</div>' +
        '</div>' +
        '<div class="area-groups">' + groupsHtml + '</div>' +
      '</section>';

    /* 连战：4 条路线，前三条按「心中的 X」击败 flag 判定踏破 */
    var gauntlets = slot.gauntlets || [];
    var gauntletCleared = 0;
    var gauntletJudgeable = 0;
    gauntlets.forEach(function (g) {
      if (g.cleared === true) gauntletCleared++;
      if (g.cleared !== null && g.cleared !== undefined) gauntletJudgeable++;
    });
    var gauntletsHtml = '';
    if (gauntlets.length) {
      var gCards = gauntlets.map(function (g, gi) {
        var cleared = g.cleared === true;
        var unknown = g.cleared === null || g.cleared === undefined;
        var gCls = 'gauntlet' + (cleared ? ' is-cleared' : '') + (unknown ? ' is-unknown' : '');
        var gTag = unknown ? '无记录' : (cleared ? '已踏破' : '未踏破');
        var gMark = unknown ? '–' : (cleared ? ICON_CHECK : '');
        var chain = g.chain || [];
        var chainHtml = chain.map(function (name, ci) {
          var last = ci === chain.length - 1;
          var nodeCls = 'g-node' + (last && chain.length > 1 ? ' is-final' : '');
          return '<span class="' + nodeCls + '">' + esc(name) + '</span>' +
            (last ? '' : '<span class="g-arrow" aria-hidden="true">→</span>');
        }).join('');
        var tip = unknown
          ? '无奖励道具，也没有可辨认的通关标记'
          : '事件 flag ' + (g.flagIds || []).join(' / ');
        return '<article class="' + gCls + '" style="--i:' + gi + '" title="' + esc(tip) + '">' +
          '<div class="g-top">' +
            '<span class="g-mark" aria-hidden="true">' + gMark + '</span>' +
            '<div class="g-title"><span class="g-name">' + esc(g.name) + '</span><span class="g-en">' + esc(g.nameEn) + '</span></div>' +
            '<span class="g-tag">' + gTag + '</span>' +
          '</div>' +
          '<div class="g-chain">' + chainHtml + '</div>' +
          (g.reward ? '<div class="g-reward">' + esc(g.reward) + '</div>' : '') +
        '</article>';
      }).join('');
      gauntletsHtml = '<section class="gauntlets" aria-labelledby="gauntletTitle">' +
        '<div class="section-head">' +
          '<div class="section-title"><h2 id="gauntletTitle">连战</h2><span class="section-en">GAUNTLET OF STRENGTH</span></div>' +
          '<span class="g-summary">已踏破 ' + gauntletCleared + ' / ' + gauntletJudgeable + '</span>' +
        '</div>' +
        '<div class="gauntlet-grid">' + gCards + '</div>' +
      '</section>';
    }

    var foot = '<footer class="page-foot">' +
      '<span>狼迹 · SEKIRO SAVE ATLAS</span>' +
      '<span>扫描于 ' + esc((state.data && state.data.scannedAtText) || '—') + ' · 只读</span>' +
    '</footer>';

    view.innerHTML = hero + statsHtml + cycleHtml + collectionHtml + gauntletsHtml + bossesHtml + foot;
    runCountUps(view, !!animate);
  }

  function renderAll(animate) {
    renderSidebar();
    renderView(animate);
  }

  /* ---------- 主题 ---------- */
  function syncThemeButton() {
    var dark = document.documentElement.dataset.theme === 'dark';
    var btn = $('#themeBtn');
    btn.setAttribute('aria-label', dark ? '切换到浅色外观' : '切换到深色外观');
    btn.setAttribute('title', dark ? '切换到浅色外观' : '切换到深色外观');
  }
  function toggleTheme() {
    var next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
    syncThemeButton();
  }

  /* ---------- 事件 ---------- */
  function focusAfterRender(selector) {
    // 重绘会替换节点，把键盘焦点放回同一逻辑控件上；同步 + 下一帧各试一次
    function focus() {
      var target = selector && document.querySelector(selector);
      if (target) target.focus({ preventScroll: true });
    }
    focus();
    requestAnimationFrame(focus);
  }

  document.addEventListener('click', function (e) {
    var el = e.target.closest('[data-action]');
    if (!el) return;
    var action = el.dataset.action;
    if (action === 'select-save') {
      if (state.currentId !== el.dataset.id) {
        state.currentId = el.dataset.id;
        state.slotIndex = 0;
        state.filter = 'all';
        renderAll(true);
        focusAfterRender('[data-action="select-save"][data-id="' + state.currentId + '"]');
      }
    } else if (action === 'select-slot') {
      state.slotIndex = Number(el.dataset.index) || 0;
      state.filter = 'all';
      renderAll(true);
      focusAfterRender('[data-action="select-slot"][data-index="' + state.slotIndex + '"]');
    } else if (action === 'filter') {
      if (state.filter !== el.dataset.filter) {
        state.filter = el.dataset.filter;
        renderView(false);
        focusAfterRender('[data-action="filter"][data-filter="' + state.filter + '"]');
      }
    }
  });

  $('#themeBtn').addEventListener('click', toggleTheme);

  /* 重新扫描 */
  var rescanBtn = $('#rescanBtn');
  rescanBtn.addEventListener('click', function () {
    if (!IS_HTTP) {
      showToast('当前是静态预览；通过本地服务打开后才能重新扫描');
      return;
    }
    rescanBtn.classList.add('is-busy');
    fetch('/api/scan', { method: 'POST' })
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (data) {
        state.data = data;
        state.imported = [];
        var ids = allSaves().map(function (s) { return s.id; });
        if (ids.indexOf(state.currentId) === -1) {
          state.currentId = (data.saves.filter(function (s) { return s.isCloud; })[0] || data.saves[0] || {}).id || null;
          state.slotIndex = 0;
          state.filter = 'all';
        }
        renderAll(true);
        showToast('已重新扫描：' + data.totals.accounts + ' 个账号 / ' + data.totals.slots + ' 个槽位');
      })
      .catch(function (err) { showToast('扫描失败：' + err.message); })
      .finally(function () { rescanBtn.classList.remove('is-busy'); });
  });

  /* 拖入 .sl2 解析 */
  var overlay = $('#dropOverlay');
  var dragDepth = 0;
  function hasFiles(e) {
    return e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types || [], 'Files') !== -1;
  }
  window.addEventListener('dragenter', function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth++;
    overlay.hidden = false;
  });
  window.addEventListener('dragover', function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
  });
  window.addEventListener('dragleave', function (e) {
    if (!hasFiles(e)) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) overlay.hidden = true;
  });
  window.addEventListener('drop', function (e) {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dragDepth = 0;
    overlay.hidden = true;
    var file = e.dataTransfer.files && e.dataTransfer.files[0];
    if (!file) return;
    if (!IS_HTTP) {
      showToast('拖入解析需要通过本地服务打开页面');
      return;
    }
    if (file.size > 64 * 1024 * 1024) {
      showToast('文件超过 64MB，不像是只狼的 S0000.sl2');
      return;
    }
    showToast('正在解析 ' + file.name + '…');
    file.arrayBuffer().then(function (buf) {
      return fetch('/api/parse', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: buf });
    }).then(function (r) {
      return r.json().then(function (j) { return { ok: r.ok, body: j }; });
    }).then(function (res) {
      if (!res.ok || res.body.error) throw new Error(res.body.error || '解析失败');
      var rec = res.body.save;
      rec.id = 'imported-' + String(rec.sha1 || '').slice(0, 10);
      rec.fileName = file.name;
      rec.isImported = true;
      state.imported = [rec];
      state.currentId = rec.id;
      state.slotIndex = 0;
      state.filter = 'all';
      renderAll(true);
      showToast('已解析 ' + file.name + '（临时，不写入磁盘）');
    }).catch(function (err) {
      showToast('解析失败：' + err.message);
    });
  });

  /* 系统外观变化（用户未手动选择时跟随） */
  try {
    var mq = window.matchMedia('(prefers-color-scheme: dark)');
    mq.addEventListener('change', function (e) {
      var saved = null;
      try { saved = localStorage.getItem(THEME_KEY); } catch (err) {}
      if (saved) return;
      document.documentElement.dataset.theme = e.matches ? 'dark' : 'light';
      syncThemeButton();
    });
  } catch (e) {}

  /* ---------- 启动 ---------- */
  function boot() {
    if (!DATA) {
      view.innerHTML = '<div class="empty">还没有扫描数据。请通过本地服务打开页面。</div>';
      syncThemeButton();
      return;
    }
    var list = state.data.saves || [];
    var wanted = null;
    try {
      wanted = new URLSearchParams(location.search).get('account');
    } catch (e) {}
    var preferred = (wanted && list.filter(function (s) { return s.id === wanted || s.steamId64 === wanted; })[0]) ||
      list.filter(function (s) { return s.isCloud; })[0] || list[0];
    state.currentId = preferred ? preferred.id : null;
    syncThemeButton();
    renderAll(true);

    if (IS_HTTP) {
      var pullState = function () {
        return fetch('/api/state', { cache: 'no-store' }).then(function (r) { return r.ok ? r.json() : null; }).then(function (fresh) {
          if (!fresh || !fresh.saves) return;
          var sameSaves = JSON.stringify(fresh.totals) === JSON.stringify(state.data.totals) && fresh.scannedAt === state.data.scannedAt;
          var trackerJson = JSON.stringify(fresh.tracker || null);
          if (sameSaves && trackerJson === JSON.stringify(state.data.tracker || null)) return;
          if (!sameSaves) {
            state.data = fresh;
            if (!allSaves().some(function (s) { return s.id === state.currentId; })) {
              state.currentId = (fresh.saves[0] || {}).id || null;
            }
            renderAll(true);
          } else {
            // 存档没变，只是 Mod 记录了新的阵亡：只刷新图鉴里的阵亡数字
            state.data.tracker = fresh.tracker || null;
            renderView(false);
          }
        }).catch(function () {});
      };
      pullState();
      setInterval(pullState, 10000);
    }
  }

  boot();
})();
