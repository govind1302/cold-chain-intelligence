/* dc-lite.js: a small runtime that renders the Cold Chain Monitor screens outside the claude.ai canvas.
 *
 * Each page carries two scripts written by build_static.py:
 *   <script type="text/x-dc-template">  the screen's template (the markup between <x-dc> and </x-dc>)
 *   <script type="text/x-dc">           the screen's logic: class Component extends DCLogic { renderVals() {...} }
 * The template language (as the screens use it):
 *   {{ a.b }}            a dotted lookup in the values renderVals() returns (also true / false / null / numbers)
 *   attr="{{ x }}"       the raw value (a function for onClick, a boolean for disabled, a string for style ...)
 *   attr="a {{x}} b"     an interpolated string
 *   <sc-if value="{{c}}">...</sc-if>             children only when c is truthy
 *   <sc-for list="{{xs}}" as="x">...</sc-for>    children once per item, with x and $index in scope
 *   <helmet>...</helmet>                          page-level <link> and <style>, moved to <head>
 *   onClick, onChange, onFocus, onMouseEnter, onMouseLeave
 * The template is parsed here (not by the browser), because an HTML parser moves <sc-for> out of tables and drops it
 * inside <select>. Rendering builds a light virtual tree and patches the page in place, so inputs keep focus.
 * No dependencies. Written for this prototype; it is not the claude.ai canvas runtime.
 */
(function () {
  'use strict';
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var VOID = { area: 1, base: 1, br: 1, col: 1, embed: 1, hr: 1, img: 1, input: 1, link: 1, meta: 1, source: 1, track: 1, wbr: 1 };
  var RAW = { style: 1, script: 1 };
  var BOOL_ATTR = { disabled: 1, readonly: 1, checked: 1, selected: 1, hidden: 1, required: 1, multiple: 1, open: 1 };
  var EVENTS = { onclick: 'click', onchange: 'change', onfocus: 'focus', onblur: 'blur', onmouseenter: 'mouseenter',
                 onmouseleave: 'mouseleave', onmousemove: 'mousemove', oninput: 'input', onkeydown: 'keydown', onsubmit: 'submit' };
  var ENT = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ' };

  function decode(s) {
    return s.replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z]+);/g, function (m, e) {
      if (e[0] === '#') return String.fromCodePoint(e[1] === 'x' || e[1] === 'X' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10));
      return ENT[e] !== undefined ? ENT[e] : m;
    });
  }

  // ---------------------------------------------------------------- parser: template text -> tree
  function parse(src) {
    var root = { tag: '#root', attrs: [], children: [] }, stack = [root], i = 0, n = src.length;
    function top() { return stack[stack.length - 1]; }
    while (i < n) {
      if (src.startsWith('<!--', i)) { var c = src.indexOf('-->', i + 4); i = c < 0 ? n : c + 3; continue; }
      if (src[i] === '<' && src[i + 1] === '/') {
        var e = src.indexOf('>', i); var name = src.slice(i + 2, e).trim().toLowerCase(); i = e + 1;
        for (var k = stack.length - 1; k > 0; k--) { if (stack[k].tag.toLowerCase() === name) { stack.length = k; break; } }
        continue;
      }
      if (src[i] === '<' && /[A-Za-z]/.test(src[i + 1] || '')) {
        var j = i + 1; while (j < n && /[A-Za-z0-9:_-]/.test(src[j])) j++;
        var tag = src.slice(i + 1, j), attrs = [], selfClose = false;
        while (j < n) {
          while (j < n && /\s/.test(src[j])) j++;
          if (src[j] === '>') { j++; break; }
          if (src[j] === '/' && src[j + 1] === '>') { selfClose = true; j += 2; break; }
          var a = j; while (j < n && !/[\s=>]/.test(src[j]) && !(src[j] === '/' && src[j + 1] === '>')) j++;
          var an = src.slice(a, j), av = '';
          while (j < n && /\s/.test(src[j])) j++;
          if (src[j] === '=') {
            j++; while (j < n && /\s/.test(src[j])) j++;
            var q = src[j];
            if (q === '"' || q === "'") { var z = src.indexOf(q, j + 1); av = src.slice(j + 1, z); j = z + 1; }
            else { var b = j; while (j < n && !/[\s>]/.test(src[j])) j++; av = src.slice(b, j); }
          }
          if (an) attrs.push([an, decode(av)]);
        }
        var node = { tag: tag, attrs: attrs, children: [] };
        top().children.push(node);
        var lt = tag.toLowerCase();
        if (RAW[lt]) {
          var endTag = src.toLowerCase().indexOf('</' + lt, j);
          node.children.push({ text: src.slice(j, endTag < 0 ? n : endTag), raw: true });
          i = endTag < 0 ? n : src.indexOf('>', endTag) + 1; continue;
        }
        if (!selfClose && !VOID[lt]) stack.push(node);
        i = j; continue;
      }
      var t = src.indexOf('<', i + 1); if (t < 0) t = n;
      var txt = src.slice(i, t);
      if (txt) top().children.push({ text: decode(txt) });
      i = t;
    }
    return root;
  }

  // ---------------------------------------------------------------- values
  var WHOLE = /^\s*\{\{\s*([^{}]+?)\s*\}\}\s*$/, HOLES = /\{\{\s*([^{}]+?)\s*\}\}/g;
  function lookup(path, scope) {
    if (path === 'true') return true; if (path === 'false') return false; if (path === 'null') return null;
    if (/^-?\d+(\.\d+)?$/.test(path)) return parseFloat(path);
    if (/^'.*'$|^".*"$/.test(path)) return path.slice(1, -1);
    var parts = path.split('.'), v = scope;
    for (var k = 0; k < parts.length; k++) { if (v === null || v === undefined) return undefined; v = v[parts[k]]; }
    return v;
  }
  function str(v) { return v === null || v === undefined ? '' : String(v); }
  function attrValue(raw, scope) {
    var m = WHOLE.exec(raw);
    if (m) return lookup(m[1], scope);
    if (raw.indexOf('{{') < 0) return raw;
    return raw.replace(HOLES, function (_, p) { return str(lookup(p, scope)); });
  }

  // ---------------------------------------------------------------- render: tree + values -> virtual nodes
  function render(nodes, scope, out, svg) {
    for (var k = 0; k < nodes.length; k++) {
      var nd = nodes[k];
      if (nd.text !== undefined) {
        var t = nd.raw ? nd.text : nd.text.replace(HOLES, function (_, p) { return str(lookup(p, scope)); });
        if (t) out.push({ text: t });
        continue;
      }
      var lt = nd.tag.toLowerCase();
      if (lt === 'helmet') continue;
      if (lt === 'sc-if') {
        var cond = attrValue(get(nd, 'value') || '', scope);
        if (cond) render(nd.children, scope, out, svg);
        continue;
      }
      if (lt === 'sc-for') {
        var list = attrValue(get(nd, 'list') || '', scope) || [], as = get(nd, 'as') || 'item';
        for (var q = 0; q < list.length; q++) {
          var s2 = Object.create(scope); s2[as] = list[q]; s2.$index = q;
          render(nd.children, s2, out, svg);
        }
        continue;
      }
      var isSvg = svg || lt === 'svg';
      var v = { tag: isSvg ? nd.tag : lt, svg: isSvg, attrs: {}, on: {}, children: [] };
      for (var a = 0; a < nd.attrs.length; a++) {
        var name = nd.attrs[a][0], raw = nd.attrs[a][1], ln = name.toLowerCase();
        if (ln.indexOf('hint-') === 0) continue;
        var val = attrValue(raw, scope);
        if (EVENTS[ln]) { if (typeof val === 'function') v.on[ln] = val; continue; }
        if (ln === 'classname') name = 'class'; else if (ln === 'htmlfor') name = 'for';
        v.attrs[isSvg ? name : ln] = val;
      }
      render(nd.children, scope, v.children, isSvg && lt !== 'foreignobject');
      out.push(v);
    }
    return out;
  }
  function get(nd, name) { for (var k = 0; k < nd.attrs.length; k++) if (nd.attrs[k][0].toLowerCase() === name) return nd.attrs[k][1]; return null; }

  // ---------------------------------------------------------------- patch: virtual nodes -> page
  function dispatch(e) { var h = this.__dc && this.__dc[e.type]; if (h) h.call(this, e); }
  function create(v) {
    if (v.text !== undefined) return document.createTextNode(v.text);
    var el = v.svg ? document.createElementNS(SVG_NS, v.tag) : document.createElement(v.tag);
    el.__dc = {}; el.__attrs = {};
    update(el, v);
    return el;
  }
  function eventType(el, ln) {
    if (ln !== 'onchange') return EVENTS[ln];
    var tg = el.tagName.toLowerCase(), tp = (el.getAttribute('type') || '').toLowerCase();
    if (tg === 'textarea') return 'input';
    if (tg === 'input' && tp !== 'checkbox' && tp !== 'radio' && tp !== 'file') return 'input';   // React-style onChange
    return 'change';
  }
  function setAttr(el, name, val, svg) {
    var ln = name.toLowerCase();
    if (!svg && (ln === 'value' || ln === 'checked')) return;                    // properties, set after children
    if (val === false || val === null || val === undefined) { el.removeAttribute(name); return; }
    if (BOOL_ATTR[ln] && !svg) { if (val === true || val === 'true' || val === '') el.setAttribute(name, ''); else el.removeAttribute(name); return; }
    el.setAttribute(name, val === true ? 'true' : String(val));
  }
  function update(el, v) {
    var old = el.__attrs || {}, k;
    for (k in old) if (!(k in v.attrs)) el.removeAttribute(k);
    for (k in v.attrs) if (old[k] !== v.attrs[k]) setAttr(el, k, v.attrs[k], v.svg);
    el.__attrs = v.attrs;
    var want = {};
    for (k in v.on) { var t = eventType(el, k); want[t] = v.on[k]; }
    for (t in want) { if (!el.__dc[t]) el.addEventListener(t, dispatch); el.__dc[t] = want[t]; }
    for (t in el.__dc) if (!want[t]) { el.removeEventListener(t, dispatch); delete el.__dc[t]; }
    patchChildren(el, v.children);
    if (!v.svg) {
      if ('value' in v.attrs) { var nv = str(v.attrs.value); if (el.value !== nv) el.value = nv; }
      if ('checked' in v.attrs) el.checked = !!v.attrs.checked;
    }
  }
  function same(node, v) {
    if (v.text !== undefined) return node.nodeType === 3;
    return node.nodeType === 1 && node.__attrs && node.localName === (v.svg ? v.tag : v.tag) && (node.namespaceURI === SVG_NS) === v.svg;
  }
  function patchChildren(parent, vs) {
    var nodes = parent.childNodes, k;
    for (k = 0; k < vs.length; k++) {
      var cur = nodes[k], v = vs[k];
      if (!cur) { parent.appendChild(create(v)); continue; }
      if (!same(cur, v)) { parent.replaceChild(create(v), cur); continue; }
      if (v.text !== undefined) { if (cur.data !== v.text) cur.data = v.text; }
      else update(cur, v);
    }
    while (nodes.length > vs.length) parent.removeChild(parent.lastChild);
  }

  // ---------------------------------------------------------------- component base class
  function DCLogic(props) { this.props = props || {}; this.state = {}; }
  DCLogic.prototype.setState = function (o) {
    var next = typeof o === 'function' ? o(this.state, this.props) : o;
    this.state = Object.assign(this.state || {}, next);
    if (this.__schedule) this.__schedule();
  };
  DCLogic.prototype.forceUpdate = function () { if (this.__schedule) this.__schedule(); };
  window.DCLogic = DCLogic;

  function mount() {
    var tplEl = document.querySelector('script[type="text/x-dc-template"]');
    var logicEl = document.querySelector('script[type="text/x-dc"]');
    if (!tplEl) return;
    var tree = parse(tplEl.textContent);
    // helmet: page-level links and styles go to <head> once
    (function walk(nodes) {
      nodes.forEach(function (nd) {
        if (nd.tag && nd.tag.toLowerCase() === 'helmet') {
          render(nd.children, {}, []).forEach(function (v) { if (v.tag) document.head.appendChild(create(v)); });
        } else if (nd.children) walk(nd.children);
      });
    })(tree.children);
    var Component = logicEl ? new Function('DCLogic', logicEl.textContent + '\n;return Component;')(DCLogic) : null;
    var comp = Component ? new Component({}) : { renderVals: function () { return {}; } };
    var host = document.getElementById('dc-root') || document.body;
    var queued = false;
    function draw() {
      queued = false;
      var vals;
      try { vals = comp.renderVals ? comp.renderVals() : {}; }
      catch (err) { console.error('renderVals failed', err); return; }
      patchChildren(host, render(tree.children, vals || {}, []));
    }
    comp.__schedule = function () { if (!queued) { queued = true; Promise.resolve().then(draw); } };
    draw();
    if (comp.componentDidMount) comp.componentDidMount();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount); else mount();
})();
