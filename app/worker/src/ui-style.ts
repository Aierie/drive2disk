/** The look shared by the admin page (access-page.ts) and the person's page (/me in mcp.ts): colour tokens with a dark
 *  scheme, header, panels, controls, badges, command blocks and tables. Plain CSS, no template expressions. */
export const UI_CSS = `
 :root{color-scheme:light dark;
  --bg:#fafafa;--panel:#fff;--sub:#f4f4f5;--bd:#e4e4e7;--bd2:#d4d4d8;--fg:#18181b;--mut:#71717a;--faint:#a1a1aa;
  --pri:#18181b;--pri-fg:#fafafa;--ok:#15803d;--ok-bg:#f0fdf4;--info:#2563eb;--info-bg:#eff6ff;--bad:#dc2626;--bad-bg:#fef2f2;
  --warn:#a16207;--warn-bg:#fefce8;--code:#0a0a0a;--code-fg:#e4e4e7;--ring:rgba(24,24,27,.18);
  --shadow:0 1px 2px rgba(0,0,0,.04);--r:8px;--z-header:100;--z-toast:400}
 @media (prefers-color-scheme:dark){:root{
  --bg:#09090b;--panel:#111113;--sub:#18181b;--bd:#27272a;--bd2:#3f3f46;--fg:#fafafa;--mut:#a1a1aa;--faint:#71717a;
  --pri:#fafafa;--pri-fg:#09090b;--ok:#4ade80;--ok-bg:rgba(74,222,128,.08);--info:#60a5fa;--info-bg:rgba(96,165,250,.08);
  --bad:#f87171;--bad-bg:rgba(248,113,113,.08);--warn:#facc15;--warn-bg:rgba(250,204,21,.08);--code:#000;--code-fg:#d4d4d8;
  --ring:rgba(250,250,250,.22);--shadow:none}}
 *{box-sizing:border-box}
 html{background:var(--bg)}
 body{margin:0;font:14px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",sans-serif;color:var(--fg);background:var(--bg);-webkit-font-smoothing:antialiased}
 .phase{font-variant-numeric:tabular-nums}
 a{color:inherit;text-decoration:underline;text-decoration-color:var(--bd2);text-underline-offset:3px;transition:text-decoration-color .15s ease-out}
 a:hover{text-decoration-color:currentColor}
 code,.cmd{font:12.5px/1.6 ui-monospace,"SF Mono",SFMono-Regular,Menlo,Consolas,monospace}
 code{background:var(--sub);border:1px solid var(--bd);border-radius:5px;padding:0 5px}
 .mut{color:var(--mut)} .small{font-size:13px} .hidden{display:none!important}
 h1,h2,h3{text-wrap:balance;margin:0;letter-spacing:-.01em}

 /* Header */
 .top{position:sticky;top:0;z-index:var(--z-header);background:color-mix(in srgb,var(--bg) 94%,transparent);backdrop-filter:saturate(1.4) blur(8px);border-bottom:1px solid var(--bd)}
 .top-in{max-width:1120px;margin:0 auto;padding:0 24px;height:56px;display:flex;align-items:center;gap:12px}
 .brand{display:flex;align-items:center;gap:10px;font-weight:600;letter-spacing:-.01em}
 .mark{width:22px;height:22px;border-radius:6px;background:var(--pri);color:var(--pri-fg);display:grid;place-items:center}
 .top-r{margin-left:auto;display:flex;align-items:center;gap:8px}
 .tabs{max-width:1120px;margin:0 auto;padding:0 16px;display:flex;gap:2px;overflow-x:auto;scrollbar-width:none}
 .tabs a{padding:10px 8px 11px;color:var(--mut);text-decoration:none;font-size:13.5px;border-bottom:2px solid transparent;transition:color .15s ease-out,border-color .15s ease-out;white-space:nowrap}
 .tabs a:hover{color:var(--fg)} .tabs a.on{color:var(--fg);border-color:var(--fg)}

 main{max-width:1120px;margin:0 auto;padding:28px 24px 80px}
 [id]{scroll-margin-top:112px}
 .page-h{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;margin:4px 0 20px}
 .page-h h1{font-size:24px;font-weight:600}
 section.blk{margin-top:36px} section.blk:first-child{margin-top:4px}
 section.quiet{margin-top:56px;padding-top:24px;border-top:1px solid var(--bd)}
 section.quiet .sec-h h2{font-size:13px;font-weight:500;color:var(--mut)}
 .sec-h{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;margin-bottom:12px}
 .sec-h h2{font-size:16px;font-weight:600}
 .sec-h p{margin:4px 0 0;color:var(--mut);font-size:13.5px;max-width:72ch}

 /* Panels */
 .panel{background:var(--panel);border:1px solid var(--bd);border-radius:var(--r);box-shadow:var(--shadow)}
 .panel-b{padding:16px}
 .panel-f{border-top:1px solid var(--bd);padding:12px 16px;background:var(--sub);border-radius:0 0 var(--r) var(--r);display:flex;align-items:center;gap:12px;flex-wrap:wrap}

 /* Controls */
 .row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
 input[type=text],input[type=email],input[type=password],input[type=datetime-local]{font:inherit;font-size:14px;height:36px;padding:0 12px;border:1px solid var(--bd);border-radius:6px;background:var(--panel);color:inherit;transition:border-color .15s ease-out,box-shadow .15s ease-out}
 input::placeholder{color:var(--faint)}
 input:hover{border-color:var(--bd2)}
 input:focus{outline:none;border-color:var(--bd2);box-shadow:0 0 0 3px var(--ring)}
 input.wide{flex:1;min-width:0}
 button{font:inherit;font-size:13.5px;font-weight:500;height:36px;padding:0 14px;border-radius:6px;border:1px solid var(--bd);background:var(--panel);color:var(--fg);cursor:pointer;white-space:nowrap;transition:background-color .15s ease-out,border-color .15s ease-out,color .15s ease-out,transform .15s ease-out}
 button:hover{background:var(--sub);border-color:var(--bd2)}
 button:active{transform:scale(.97)}
 button:focus-visible{outline:2px solid var(--fg);outline-offset:2px}
 button.primary{background:var(--pri);border-color:var(--pri);color:var(--pri-fg)}
 button.primary:hover{background:color-mix(in srgb,var(--pri) 86%,var(--bg))}
 button.danger{color:var(--bad)}
 button.danger:hover{background:var(--bad-bg);border-color:color-mix(in srgb,var(--bad) 40%,var(--bd))}
 button.sm{height:30px;padding:0 10px;font-size:13px}
 label.chk{display:inline-flex;gap:8px;align-items:center;height:30px;padding:0 10px;margin:0 6px 6px 0;border:1px solid var(--bd);border-radius:6px;background:var(--panel);cursor:pointer;font-size:13.5px;transition:border-color .15s ease-out,background-color .15s ease-out}
 label.chk:hover{border-color:var(--bd2)}
 label.chk:has(input:checked){border-color:var(--fg);background:var(--sub)}
 label.chk:has(+ label.wrl){border-top-right-radius:0;border-bottom-right-radius:0;margin-right:0}
 span.pair{display:inline-flex;white-space:nowrap}
 label.chk.wrl{margin-left:-1px;border-top-left-radius:0;border-bottom-left-radius:0;color:var(--mut)}
 input[type=checkbox]{accent-color:var(--pri);width:14px;height:14px;margin:0}

 /* Badges */
 .badge{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:500;height:22px;padding:0 8px;border-radius:99px;border:1px solid var(--bd);background:var(--sub);color:var(--mut);white-space:nowrap}
 .badge::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor;flex:none}
 .ready,.active{color:var(--ok)} .badge.ready,.badge.active{background:var(--ok-bg);border-color:color-mix(in srgb,var(--ok) 25%,transparent)}
 .syncing,.queued{color:var(--info)} .badge.syncing,.badge.queued{background:var(--info-bg);border-color:color-mix(in srgb,var(--info) 25%,transparent)}
 .badge.syncing::before,.badge.queued::before{animation:pulse 1.4s ease-in-out infinite}
 .error,.revoked{color:var(--bad)} .badge.error,.badge.revoked{background:var(--bad-bg);border-color:color-mix(in srgb,var(--bad) 25%,transparent)}
 .removing,.ended{color:var(--mut)}
 @keyframes pulse{50%{opacity:.35}}
 @media (prefers-reduced-motion:reduce){.badge::before{animation:none!important}}

 /* Folder and space cards */
 .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:12px;margin-top:12px}
 .card{background:var(--panel);border:1px solid var(--bd);border-radius:var(--r);box-shadow:var(--shadow);display:flex;flex-direction:column;transition:border-color .15s ease-out}
 .card:hover{border-color:var(--bd2)}
 .card-h{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;padding:14px 16px 0}
 .card-t{display:flex;gap:10px;align-items:flex-start;min-width:0}
 .ico{flex:none;width:30px;height:30px;border-radius:6px;border:1px solid var(--bd);background:var(--sub);display:grid;place-items:center;color:var(--mut)}
 .title{font-weight:600;overflow-wrap:anywhere}
 .card-t a{font-size:12.5px;color:var(--mut)}
 .card-b{padding:10px 16px 14px;flex:1}
 .phase{color:var(--info);margin:2px 0 6px} .card .error.small{margin:2px 0 6px}
 dl{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:8px 0 0;font-size:13px} dt{color:var(--mut)} dd{margin:0;overflow-wrap:anywhere}
 details{margin-top:10px;font-size:13px} summary{cursor:pointer;color:var(--mut)} summary:hover{color:var(--fg)}
 details ul{margin:8px 0 0;padding-left:18px} details li{margin:2px 0}
 .card-act{display:flex;align-items:center;gap:6px;flex:none}
 .facts{display:flex;flex-direction:column;gap:2px;font-size:13.5px;color:var(--mut)} .facts .lead{color:var(--fg);font-weight:500}
 details.menu{position:relative;margin:0;font-size:13.5px}
 details.menu>summary{list-style:none;width:30px;height:30px;border:1px solid transparent;border-radius:6px;display:grid;place-items:center;color:var(--mut);transition:background-color .15s ease-out,border-color .15s ease-out}
 details.menu>summary::-webkit-details-marker{display:none}
 details.menu>summary:hover,details.menu[open]>summary{background:var(--sub);border-color:var(--bd);color:var(--fg)}
 details.menu>summary:focus-visible{outline:2px solid var(--fg);outline-offset:2px}
 .menu-b{position:absolute;right:0;top:34px;z-index:20;min-width:180px;background:var(--panel);border:1px solid var(--bd);border-radius:var(--r);box-shadow:0 8px 30px rgba(0,0,0,.12);padding:4px;display:flex;flex-direction:column}
 .menu-b a,.menu-b button{display:block;width:100%;text-align:left;height:32px;line-height:32px;padding:0 10px;border:0;border-radius:5px;background:none;font-size:13.5px;font-weight:400;text-decoration:none;color:var(--fg)}
 .menu-b a:hover,.menu-b button:hover{background:var(--sub)} .menu-b button.danger{color:var(--bad)} .menu-b button.danger:hover{background:var(--bad-bg)} .menu-b button:active{transform:none}
 .tblnote{display:flex;justify-content:flex-end;margin-top:10px;font-size:13.5px}
 #revTokens td:last-child{text-align:left}
 .empty{border:1px dashed var(--bd2);border-radius:var(--r);padding:28px 16px;text-align:center;color:var(--mut);font-size:13.5px;margin-top:12px}
 .empty p{margin:0}

 /* Command blocks */
 .cmdwrap{position:relative;margin:10px 0 0}
 .cmd{display:block;background:var(--code);color:var(--code-fg);border:1px solid var(--bd);border-radius:6px;padding:12px 14px 12px 30px;word-break:break-all;margin:0;position:relative;scrollbar-width:thin}
 .cmd::before{content:"$";position:absolute;left:13px;color:#71717a;user-select:none;pointer-events:none}
 .cmd:empty::before{content:""}

 /* Tables */
 .tbl{overflow-x:auto}
 table{border-collapse:separate;border-spacing:0;width:100%;font-size:13.5px}
 th,td{text-align:left;padding:10px 14px;border-bottom:1px solid var(--bd);vertical-align:middle}
 th{color:var(--mut);font-weight:500;font-size:12.5px;background:var(--sub);height:38px}
 th:first-child{border-top-left-radius:var(--r)} th:last-child{border-top-right-radius:var(--r)}
 tbody tr:last-child td{border-bottom:0}
 tbody tr:not(.machine):hover td{background:color-mix(in srgb,var(--sub) 60%,transparent)}
 td:last-child{text-align:right}
 tbody tr:not(.machine):not(.group) td:nth-child(3),tbody tr:not(.machine):not(.group) td:nth-child(4){white-space:nowrap;color:var(--mut);font-variant-numeric:tabular-nums}
 tr.machine td{background:var(--sub);padding-top:8px;padding-bottom:8px;font-size:12.5px;border-bottom-color:var(--bd)}
 tr.machine td:first-child{padding-left:34px;position:relative}
 tr.machine td:first-child::before{content:"";position:absolute;left:18px;top:0;bottom:50%;width:9px;border-left:1px solid var(--bd2);border-bottom:1px solid var(--bd2);border-bottom-left-radius:4px;pointer-events:none}
 tr.machine button{height:28px;font-size:12.5px;padding:0 10px}
 tr.group td{font-weight:600;font-size:12.5px;color:var(--mut);background:var(--panel)}

`;

/** The drive2disk mark: a magnifier in a dark square (the .mark element holds it). */
export const MARK_SVG = `<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="2"><circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14"/></svg>`;
