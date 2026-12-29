"use strict";
const $ = (s) => document.querySelector(s);

let dados = null;
let selHistoria = null;
let selCena = null;
let filtro = "todas";
let erroRedeSeguidos = 0;
let ultimoPreviewSeq = 0;
let ultimoVideoUrl = "";
let modoAB = false;
let gridAssinatura = "";
let storiesAssinatura = "";
let tlAssinatura = "";
let uploadModo = null; // {tipo: "pasta", pasta} | {tipo: "zip", nome, b64}
let adjMods = new Set();
let confirmCallback = null;
let reviewAssinatura = "";
let tentAssinatura = "";

const ROTULOS = {
  nova: "Não animada",
  na_fila: "Na fila",
  animando: "Animando",
  acabamento: "Acabamento",
  cancelando: "Parando...",
  revisao: "Aguardando revisão",
  pronta: "Pronta",
  erro: "Deu erro",
};

function toast(msg, ms = 3200) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add("hidden"), ms);
}

// Token de sessao embutido pelo servidor na pagina (F7).
const PV_TOKEN = ((document.querySelector('meta[name="pv-token"]') || {}).content) || "";

async function apiPost(rota, corpo, silencioErro = false, timeoutMs = 30000) {
  try {
    // F11: nenhuma requisicao pendura para sempre.
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    let r;
    try {
      r = await fetch(rota, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-PV-Token": PV_TOKEN },
        body: JSON.stringify(corpo || {}),
        signal: ctrl.signal,
      });
    } finally {
      clearTimeout(timer);
    }
    let res = {};
    try { res = await r.json(); } catch (_) {}
    const ok = r.ok && res.ok !== false;
    if (!ok && !silencioErro) {
      toast(res.erro || res.mensagem || `Não foi possível concluir a ação (HTTP ${r.status}).`, 4200);
    }
    atualizar(false); // F18: quem decide reconstruir a grade e a assinatura
    return { ok, data: res };
  } catch (e) {
    if (!silencioErro) {
      toast("Falha de comunicação com o servidor do PapelVivo.", 4200);
    }
    return { ok: false, data: { erro: String(e) } };
  }
}

function semDados() {
  // F8: clique antes do primeiro carregamento avisa, nao some.
  if (!dados) {
    toast("Carregando o PapelVivo… um instante e tente de novo.");
    return true;
  }
  return false;
}

function historiasAtivas() {
  // F9: estas funcoes nunca lancam; handler nenhum morre em silencio
  // por causa de um payload inesperado.
  try {
    if (!dados) return [];
    return dados.historias.filter((h) => !h.arquivada);
  } catch (_) { return []; }
}

function historiasArquivadas() {
  try {
    if (!dados) return [];
    return dados.historias.filter((h) => h.arquivada);
  } catch (_) { return []; }
}

function historiaAtual() {
  try {
    const ativas = historiasAtivas();
    if (!ativas.length) return null;
    return ativas.find((h) => h.id === selHistoria) || ativas[0];
  } catch (_) { return null; }
}

function cenaAtual() {
  try {
    const h = historiaAtual();
    if (!h) return null;
    return h.cenas.find((c) => c.numero === selCena) || h.cenas[0] || null;
  } catch (_) { return null; }
}

function confirmar(titulo, msg, fn) {
  $("#conf-title").textContent = titulo;
  $("#conf-msg").textContent = msg;
  confirmCallback = fn;
  $("#modal-confirm").classList.remove("hidden");
}

/* ---------- Topbar / Motor / Toggles ---------- */
function renderMotor() {
  const m = dados.motor;
  $("#engine-dot").className = "dot " + m.estado;
  const titulo = $("#engine-title");
  const sub = $("#engine-sub");
  const btn = $("#engine-btn");
  btn.classList.add("hidden");

  const tel = m.telemetria || {};
  const vramTxt = tel.vram_total_mb
    ? ` · VRAM ${(tel.vram_usada_mb / 1024).toFixed(1)}/${(tel.vram_total_mb / 1024).toFixed(1)} GB`
    : "";

  // F2: com uma cena gerando, "erro" do vigia de saude e falso
  // positivo conhecido (o HTTP do motor demora no decode de CPU);
  // nao assustar nem oferecer "tentar de novo" no meio da geracao.
  const gerando = !!dados.atual;

  if (m.estado === "pronto") {
    titulo.textContent = "Motor pronto";
    sub.textContent = (tel.gpu_nome || "RX 7600") + vramTxt;
  } else if (m.estado === "esquentando") {
    titulo.textContent = "Esquentando o motor";
    const min = Math.floor(m.decorrido_s / 60), seg = m.decorrido_s % 60;
    sub.textContent = `Compilando na GPU · ${min}m ${String(seg).padStart(2, "0")}s`;
  } else if (m.estado === "erro" && gerando) {
    titulo.textContent = "Gerando cena";
    sub.textContent = "Motor ocupado com a cena atual";
  } else if (m.estado === "erro") {
    titulo.textContent = "Motor caiu / erro";
    sub.textContent = "Veja o motivo abaixo e tente de novo";
  } else {
    titulo.textContent = "Motor desligado";
    sub.textContent = "Liga sozinho ao animar uma cena";
    btn.classList.remove("hidden");
  }

  const caixa = $("#engine-error");
  if (m.estado === "erro" && !gerando) {
    caixa.classList.remove("hidden");
    $("#engine-error-msg").textContent = m.erro || m.mensagem;
    const log = $("#engine-log");
    if (!log.classList.contains("hidden")) log.textContent = m.log_trecho || "";
  } else {
    caixa.classList.add("hidden");
  }

  const bLeve = $("#btn-modo-leve");
  bLeve.classList.toggle("on", !!dados.modo_leve);
  $("#modo-leve-label").textContent = dados.modo_leve ? "Modo Leve: ON" : "Modo Leve";

  const bPausa = $("#btn-pausar");
  bPausa.classList.toggle("paused", !!dados.pausada);
  $("#pausar-label").textContent = dados.pausada ? "Retomar fila" : "Pausar fila";

  const arch = historiasArquivadas();
  const bArch = $("#btn-arquivadas");
  bArch.classList.toggle("hidden", arch.length === 0);
  $("#arquivadas-count").textContent = String(arch.length);

  const pendTotal = Number(dados.pendentes_total || 0);
  const bTudo = $("#btn-animar-tudo");
  bTudo.classList.toggle("hidden", pendTotal === 0);
  $("#tudo-count").textContent = String(pendTotal);

  const stBanner = $("#state-banner");
  if (dados.erro_estado) {
    stBanner.textContent = "Aviso de gravação de estado (fila segue rodando): " + dados.erro_estado;
    stBanner.classList.remove("hidden");
  } else {
    stBanner.classList.add("hidden");
  }
}

/* ---------- Portao de qualidade: revisao e tentativas ---------- */
function tentativaAguardando(c) {
  const ts = (c && c.tentativas) || [];
  for (let i = ts.length - 1; i >= 0; i--) {
    if (ts[i].veredito === "aguardando") return ts[i];
  }
  return null;
}

async function acaoRevisao(acao, hid, num) {
  const rotas = {
    aprovar: "/api/cena/aprovar",
    nova: "/api/cena/nova-tentativa",
    rejeitar: "/api/cena/rejeitar",
  };
  if (acao === "rejeitar") {
    confirmar(
      "Rejeitar tentativa",
      "Rejeitar esta tentativa? O vídeo fica guardado no histórico da cena, mas nada é publicado na pasta de vídeos.",
      async () => {
        const res = await apiPost(rotas.rejeitar, { historia: hid, cena: num });
        if (res.ok) toast(res.data.mensagem || "Tentativa rejeitada.");
      }
    );
    return;
  }
  const res = await apiPost(rotas[acao], { historia: hid, cena: num });
  if (res.ok) toast(res.data.mensagem || "Feito.");
}

function renderRevisao() {
  const bar = $("#review-bar");
  const lista = [];
  for (const h of historiasAtivas()) {
    for (const c of h.cenas) {
      if (c.status === "revisao") lista.push({ h, c });
    }
  }
  $("#review-count").textContent = String(lista.length);
  bar.classList.toggle("hidden", lista.length === 0);
  const ass = lista.map(({ h, c }) => {
    const t = tentativaAguardando(c);
    return h.id + "/" + c.numero + "/" + (t ? t.seed : "") + "/" +
      ((c.tentativas || []).length);
  }).join("|");
  if (ass === reviewAssinatura) return;
  reviewAssinatura = ass;
  const el = $("#review-list");
  el.innerHTML = "";
  for (const { h, c } of lista) {
    const t = tentativaAguardando(c);
    const item = document.createElement("div");
    item.className = "rb-item";
    item.innerHTML =
      '<div class="rb-name"></div><div class="rb-seed"></div>' +
      '<div class="rb-frames"></div>' +
      '<div class="rb-actions">' +
      '<button class="btn-amber small" data-acao="aprovar">Aprovar</button>' +
      '<button class="ghost small" data-acao="nova">Nova tentativa</button>' +
      '<button class="btn-danger small" data-acao="rejeitar">Rejeitar</button></div>';
    item.querySelector(".rb-name").textContent =
      `${h.titulo} · Cena ${c.numero} · ${c.titulo}`;
    item.querySelector(".rb-seed").textContent = t
      ? `Seed ${t.seed} · ${t.quando || ""}` : "";
    const fr = item.querySelector(".rb-frames");
    for (const q of (t ? t.quadros || [] : [])) {
      const im = document.createElement("img");
      im.src = q;
      im.alt = "Quadro da tentativa";
      fr.appendChild(im);
    }
    item.onclick = (e) => {
      if (e.target.closest("button")) return;
      selHistoria = h.id;
      selCena = c.numero;
      modoAB = false;
      gridAssinatura = "";
      renderTudo(true);
    };
    for (const b of item.querySelectorAll("button[data-acao]")) {
      b.onclick = (e) => {
        e.stopPropagation();
        acaoRevisao(b.dataset.acao, h.id, c.numero);
      };
    }
    el.appendChild(item);
  }
}

function renderTentativas(h, c) {
  const box = $("#tent-box");
  const tents = c.tentativas || [];
  box.classList.toggle("hidden", tents.length === 0);
  const ass = h.id + "/" + c.numero + "/" + tents.map(
    (t) => t.seed + ":" + t.veredito + ":" + (t.quadros || []).length
  ).join(",");
  if (ass === tentAssinatura) return;
  tentAssinatura = ass;
  const el = $("#tent-list");
  el.innerHTML = "";
  const nomes = {
    aguardando: "AGUARDANDO",
    aprovada: "APROVADA",
    rejeitada: "REJEITADA",
  };
  for (let i = tents.length - 1; i >= 0; i--) {
    const t = tents[i];
    const item = document.createElement("div");
    item.className = "tent-item";
    const meta = document.createElement("div");
    meta.className = "tent-meta";
    const v = document.createElement("span");
    v.className = "tent-veredito " + (t.veredito || "aguardando");
    v.textContent = nomes[t.veredito] || t.veredito;
    const info = document.createElement("span");
    info.textContent = `Tentativa ${i + 1} · seed ${t.seed} · ${t.quando || ""}`;
    meta.appendChild(v);
    meta.appendChild(info);
    item.appendChild(meta);
    const fr = document.createElement("div");
    fr.className = "tent-frames";
    for (const q of t.quadros || []) {
      const im = document.createElement("img");
      im.src = q;
      im.alt = "Quadro da tentativa";
      fr.appendChild(im);
    }
    item.appendChild(fr);
    el.appendChild(item);
  }
}

/* ---------- Verificador de risco do comando ---------- */
async function analisarRisco(mov, prompt) {
  const res = await apiPost("/api/cena/verificar",
    { movimento: mov || "", prompt: prompt || "" }, true);
  return res.ok && res.data && res.data.nivel ? res.data : null;
}

async function verificarComando(mov, prompt) {
  const box = $("#risk-box");
  const d = await analisarRisco(mov, prompt);
  if (!d) {
    box.classList.add("hidden");
    return null;
  }
  box.className = "risk-box " + d.nivel;
  box.innerHTML = "";
  const nomes = { alto: "RISCO ALTO", medio: "RISCO MÉDIO", baixo: "RISCO BAIXO" };
  const titulo = document.createElement("div");
  const forte = document.createElement("span");
  forte.className = "rk-nivel";
  forte.textContent = nomes[d.nivel] || d.nivel;
  titulo.appendChild(forte);
  titulo.appendChild(document.createTextNode(
    d.nivel === "baixo"
      ? " · comando contido, dentro do padrao seguro"
      : " · confira antes de gastar uma geracao"));
  box.appendChild(titulo);
  if (!d.achados || !d.achados.length) {
    const p = document.createElement("div");
    p.className = "rk-item";
    p.textContent = "Nenhum termo de risco encontrado neste comando.";
    box.appendChild(p);
  }
  for (const a of d.achados || []) {
    const item = document.createElement("div");
    item.className = "rk-item";
    const termo = document.createElement("span");
    termo.className = "rk-termo";
    termo.textContent = "“" + a.termo + "” · ";
    item.appendChild(termo);
    item.appendChild(document.createTextNode(a.motivo || ""));
    const sug = document.createElement("span");
    sug.className = "rk-sug";
    sug.textContent = "Contenção: " + (a.sugestao || "");
    item.appendChild(sug);
    box.appendChild(item);
  }
  return d;
}

/* ---------- Prateleira de Historias ---------- */
function renderHistorias() {
  const el = $("#stories");
  const ativas = historiasAtivas();
  const hAtual = historiaAtual();
  const estilosMap = Object.fromEntries((dados.estilos || []).map((e) => [e.id, e]));
  const receitasMap = Object.fromEntries((dados.receitas || []).map((r) => [r.id, r]));

  const novaAss = ativas.map((h) => h.id + ":" + h.titulo).join("|");
  if (novaAss !== storiesAssinatura) {
    storiesAssinatura = novaAss;
    el.innerHTML = "";
    for (const h of ativas) {
      const b = document.createElement("div");
      b.className = "story";
      b.dataset.hid = h.id;
      b.setAttribute("role", "button");
      b.tabIndex = 0;

      b.innerHTML =
        '<div class="story-top"><div class="sn"></div>' +
        '<button type="button" class="story-x" title="Remover história da biblioteca">×</button></div>' +
        '<div class="sm"></div>' +
        '<div class="story-badges"><span class="sbadge"></span><span class="sp"></span></div>' +
        '<div class="bar"><i></i></div>';
      b.querySelector(".sn").textContent = h.titulo;
      b.onclick = (e) => {
        if (e.target.closest(".story-x")) return;
        selHistoria = h.id;
        selCena = h.cenas.length ? h.cenas[0].numero : null;
        modoAB = false;
        gridAssinatura = "";
        tlAssinatura = "";
        renderTudo();
      };
      b.querySelector(".story-x").onclick = (e) => {
        e.stopPropagation();
        const cur = historiasAtivas().find((x) => x.id === h.id) || h;
        const aviso = cur.prontas < cur.total
          ? `Ainda faltam ${cur.total - cur.prontas} cenas para animar. Remover "${cur.titulo}" apaga a pasta desta história da biblioteca (os vídeos prontos em "Vídeos editados" continuam salvos).`
          : `Remover "${cur.titulo}" da biblioteca? Os vídeos prontos em "Vídeos editados" continuam salvos.`;
        confirmar("Remover história da biblioteca", aviso, async () => {
          const res = await apiPost("/api/historia/remover", { historia: h.id });
          if (res.ok) {
            if (selHistoria === h.id) selHistoria = null;
            storiesAssinatura = "";
            gridAssinatura = "";
            tlAssinatura = "";
            toast(`"${cur.titulo}" removida da biblioteca.`);
          }
        });
      };
      el.appendChild(b);
    }

    const add = document.createElement("button");
    add.className = "addstory";
    add.innerHTML =
      '<div class="plus">+</div><div class="at">Nova história</div>' +
      '<div class="as">Pasta ou .ZIP</div>';
    add.onclick = abrirModalUpload;
    el.appendChild(add);
  }

  for (const h of ativas) {
    const b = el.querySelector(`.story[data-hid="${CSS.escape(h.id)}"]`);
    if (!b) continue;
    b.classList.toggle("on", !!(hAtual && h.id === hAtual.id));
    const est = estilosMap[h.estilo] || { badge: "Stop Motion" };
    const rec = receitasMap[h.receita] || { frames: 49 };
    const pct = h.total ? Math.round((h.prontas / h.total) * 100) : 0;
    b.querySelector(".sm").textContent =
      (h.referencia ? h.referencia + " · " : "") + h.total + " cenas";
    b.querySelector(".sbadge").textContent = `${est.badge} · ${rec.frames}q`;
    b.querySelector(".sp").textContent = `${h.prontas}/${h.total}`;
    b.querySelector(".bar i").style.width = pct + "%";
  }
}

/* ---------- Grade de Cenas (sem destruir imagens em polling!) ---------- */
function cenasFiltradas(h) {
  if (!h) return [];
  if (filtro === "faltam") return h.cenas.filter((c) => c.status !== "pronta");
  if (filtro === "prontas") return h.cenas.filter((c) => c.status === "pronta");
  if (filtro === "erro") return h.cenas.filter((c) => c.status === "erro");
  return h.cenas;
}

function preencherSelectsHistoria(h) {
  const selEst = $("#sel-estilo");
  const selRec = $("#sel-receita");
  if (!selEst.options.length && dados.estilos) {
    for (const e of dados.estilos) {
      const o = document.createElement("option");
      o.value = e.id;
      o.textContent = e.nome;
      selEst.appendChild(o);
    }
  }
  if (!selRec.options.length && dados.receitas) {
    for (const r of dados.receitas) {
      const o = document.createElement("option");
      o.value = r.id;
      o.textContent = r.nome;
      selRec.appendChild(o);
    }
  }
  if (h) {
    selEst.value = h.estilo || "papercraft-stopmotion";
    selRec.value = h.receita || "rapida";
  }
}

function renderGrade(forcarReconstrucao = false) {
  const h = historiaAtual();
  const grid = $("#grid");
  const ctrl = $("#story-controls");

  if (!h) {
    grid.innerHTML =
      '<div class="empty">Nenhuma história ativa. Clique em <b>+ Nova história</b> ou reabra uma em <b>Fechadas</b>.</div>';
    $("#grid-title").textContent = "Cenas";
    ctrl.classList.add("hidden");
    gridAssinatura = "vazio";
    return;
  }

  ctrl.classList.remove("hidden");
  preencherSelectsHistoria(h);
  $("#grid-title").textContent = h.titulo;
  const pendentesHist = h.cenas.filter(
    (c) => c.status !== "pronta" && c.status !== "revisao").length;
  const bHist = $("#btn-animar-hist");
  bHist.textContent = pendentesHist > 0 ? `Animar história (${pendentesHist})` : "História pronta";
  bHist.disabled = pendentesHist === 0;

  const lista = cenasFiltradas(h);
  const novaAss = h.id + "|" + filtro + "|" + lista.map((c) => c.numero + ":" + c.arquivo).join(",");
  const curNum = (cenaAtual() || {}).numero;

  if (forcarReconstrucao || novaAss !== gridAssinatura) {
    gridAssinatura = novaAss;
    grid.innerHTML = "";
    if (!lista.length) {
      grid.innerHTML = '<div class="empty">Nenhuma cena neste filtro.</div>';
      return;
    }
    for (const c of lista) {
      const cell = document.createElement("button");
      cell.className = "cell" + (c.numero === curNum ? " selected" : "");
      cell.dataset.num = c.numero;
      cell.innerHTML =
        '<div class="thumb"><img decoding="async"><span class="num"></span>' +
        '<div class="prog hidden"><i></i></div></div>' +
        '<div class="cap"><div class="t"></div><span class="st"><i></i><span></span></span></div>';
      const img = cell.querySelector("img");
      const thumbUrl = "/thumb/" + encodeURIComponent(h.id) + "/" + encodeURIComponent(c.arquivo);
      const origUrl = "/cena/" + encodeURIComponent(h.id) + "/" + encodeURIComponent(c.arquivo);
      img.src = thumbUrl;
      img.onerror = () => {
        if (!img.dataset.retried) {
          img.dataset.retried = "1";
          img.src = origUrl;
        }
      };
      cell.querySelector(".num").textContent = c.numero;
      cell.querySelector(".t").textContent = c.titulo;
      cell.onclick = () => {
        selCena = c.numero;
        modoAB = false;
        $("#cmd-editor").classList.add("hidden");
        $("#adjust-card").classList.add("hidden");
        atualizarSelecaoGrade();
        renderInspector();
        renderTimeline();
      };
      grid.appendChild(cell);
    }
  }
  atualizarStatusGrade(lista, curNum);
}

function atualizarSelecaoGrade() {
  const curNum = (cenaAtual() || {}).numero;
  for (const cell of $("#grid").querySelectorAll(".cell")) {
    cell.classList.toggle("selected", cell.dataset.num === curNum);
  }
}

function atualizarStatusGrade(lista, curNum) {
  const byNum = Object.fromEntries(lista.map((c) => [c.numero, c]));
  for (const cell of $("#grid").querySelectorAll(".cell")) {
    const c = byNum[cell.dataset.num];
    if (!c) continue;
    cell.classList.toggle("selected", c.numero === curNum);
    const st = cell.querySelector(".st");
    st.className = "st " + c.status;
    st.querySelector("span").textContent = ROTULOS[c.status] || c.status;
    const prog = cell.querySelector(".prog");
    if (c.status === "animando" || c.status === "acabamento") {
      prog.classList.remove("hidden");
      const pct = typeof c.progresso === "number" ? Math.max(4, c.progresso) : 6;
      prog.querySelector("i").style.width = pct + "%";
    } else {
      prog.classList.add("hidden");
    }
  }
}

/* ---------- Studio Monitor & Inspector ---------- */
function renderInspector() {
  const h = historiaAtual();
  const c = cenaAtual();
  if (!h || !c) {
    $("#insp-empty").classList.remove("hidden");
    $("#insp-body").classList.add("hidden");
    return;
  }
  $("#insp-empty").classList.add("hidden");
  $("#insp-body").classList.remove("hidden");

  $("#insp-num").textContent = `Cena ${c.numero} · ${h.titulo}`;
  $("#insp-title").textContent = c.titulo;
  const st = $("#insp-status");
  st.className = "st " + c.status;
  st.querySelector("span").textContent = ROTULOS[c.status] || c.status;

  const ocupada = c.status === "animando" || c.status === "acabamento" || c.status === "cancelando";
  const img = $("#mon-img");
  const vid = $("#mon-video");
  const live = $("#mon-live");
  const abBadge = $("#mon-ab-badge");
  const pBar = $("#player-bar");
  const rPanel = $("#render-panel");

  const origUrl = "/cena/" + encodeURIComponent(h.id) + "/" + encodeURIComponent(c.arquivo);

  if (ocupada && dados.atual && dados.atual.historia === h.id && dados.atual.numero === c.numero) {
    // Modo Render Ao Vivo
    vid.classList.add("hidden");
    vid.pause();
    ultimoVideoUrl = "";
    pBar.classList.add("hidden");
    abBadge.classList.add("hidden");
    img.classList.remove("hidden");
    rPanel.classList.remove("hidden");

    if (dados.preview_seq && dados.preview_seq > 0) {
      live.classList.remove("hidden");
      $("#mon-live-step").textContent =
        c.passo && c.total_passos ? `Passo ${c.passo}/${c.total_passos}` : "Prévia latente";
      if (dados.preview_seq !== ultimoPreviewSeq) {
        ultimoPreviewSeq = dados.preview_seq;
        img.src = "/api/preview?seq=" + dados.preview_seq;
      }
    } else {
      live.classList.add("hidden");
      if (img.getAttribute("data-src") !== origUrl) {
        img.src = origUrl;
        img.setAttribute("data-src", origUrl);
      }
    }

    const pct = typeof c.progresso === "number" ? Math.round(c.progresso) : 4;
    $("#rp-stage").textContent = c.etapa_nome || "Processando";
    $("#rp-pct").textContent = typeof c.progresso === "number" ? pct + "%" : "...";
    $("#rp-fill").style.width = Math.max(4, pct) + "%";
    $("#rp-sub").textContent = c.fase_texto || "Trabalhando...";

    const ordem = ["motor", "preparando", "gerando", "acabamento", "conferindo"];
    const idx = ordem.indexOf(c.fase || "gerando");
    for (const sp of $("#rp-steps").querySelectorAll("span")) {
      const si = ordem.indexOf(sp.dataset.s);
      sp.className = si < idx ? "done" : si === idx ? "active" : "";
    }
  } else if (c.status === "pronta" || c.status === "revisao") {
    // Modo Player Interativo (Sony Vegas style). Em revisao, o
    // /video/ serve a tentativa aguardando decisao.
    live.classList.add("hidden");
    rPanel.classList.add("hidden");
    pBar.classList.remove("hidden");

    const vUrl = "/video/" + encodeURIComponent(h.id) + "/" + encodeURIComponent(c.numero);
    if (modoAB) {
      vid.pause();
      vid.classList.add("hidden");
      img.classList.remove("hidden");
      abBadge.classList.remove("hidden");
      img.src = origUrl;
      $("#pl-ab").classList.add("on");
    } else {
      abBadge.classList.add("hidden");
      img.classList.add("hidden");
      vid.classList.remove("hidden");
      $("#pl-ab").classList.remove("on");
      if (ultimoVideoUrl !== vUrl) {
        ultimoVideoUrl = vUrl;
        vid.src = vUrl + "?t=" + Date.now();
        vid.load();
      }
    }
  } else {
    // Modo Arte Original / Erro / Fila
    vid.pause();
    vid.classList.add("hidden");
    ultimoVideoUrl = "";
    pBar.classList.add("hidden");
    live.classList.add("hidden");
    abBadge.classList.add("hidden");
    rPanel.classList.toggle("hidden", c.status !== "na_fila");
    if (c.status === "na_fila") {
      $("#rp-stage").textContent = "Na fila";
      $("#rp-pct").textContent = "Aguardando";
      $("#rp-fill").style.width = "3%";
      $("#rp-sub").textContent = "Esta cena inicia automaticamente assim que a atual terminar.";
    }
    img.classList.remove("hidden");
    if (img.getAttribute("data-src") !== origUrl) {
      img.src = origUrl;
      img.setAttribute("data-src", origUrl);
    }
  }

  // Erro da cena
  const errBox = $("#insp-error");
  if (c.status === "erro" && c.erro) {
    errBox.classList.remove("hidden");
    $("#insp-error-msg").textContent = c.erro;
    const tbtn = $("#insp-tech-btn");
    const tlog = $("#insp-tech-log");
    tbtn.classList.toggle("hidden", !c.tecnico);
    if (!tlog.classList.contains("hidden")) tlog.textContent = c.tecnico || "";
  } else {
    errBox.classList.add("hidden");
  }

  // Comando do roteiro
  $("#cmd-text").textContent = c.movimento || "Sem descrição de movimento no roteiro.";

  // Portao de qualidade: decisao sobre a tentativa aguardando
  const revBox = $("#insp-review");
  const tentAguard = c.status === "revisao" ? tentativaAguardando(c) : null;
  revBox.classList.toggle("hidden", !tentAguard);
  if (tentAguard) {
    $("#ir-info").textContent =
      `Seed ${tentAguard.seed} · gerada em ${tentAguard.quando || ""}. ` +
      "Assista no monitor, confira os quadros e decida.";
    const fr = $("#ir-frames");
    const assFr = (tentAguard.quadros || []).join(",");
    if (fr.dataset.ass !== assFr) {
      fr.dataset.ass = assFr;
      fr.innerHTML = "";
      for (const q of tentAguard.quadros || []) {
        const im = document.createElement("img");
        im.src = q;
        im.alt = "Quadro da tentativa";
        fr.appendChild(im);
      }
    }
  }
  renderTentativas(h, c);

  // Botoes de acao
  const emAndamento = ocupada || c.status === "na_fila";
  const bAnimar = $("#btn-animar");
  const bCancel = $("#btn-cancel");
  const readyRow = $("#insp-ready-row");

  bAnimar.classList.toggle("hidden", emAndamento || c.status === "revisao");
  bCancel.classList.toggle("hidden", !emAndamento);
  bAnimar.textContent = c.status === "pronta" ? "ANIMAR DE NOVO" : "ANIMAR CENA";
  bCancel.disabled = c.status === "cancelando";
  bCancel.textContent = c.status === "cancelando" ? "Parando ao fim do passo..." : "Parar geração";

  const podeAjustar = c.status === "pronta" || c.status === "erro" || c.status === "revisao";
  readyRow.classList.toggle("hidden", !podeAjustar);
  $("#btn-apagar-cena").classList.toggle("hidden",
    !(c.status === "pronta" || c.status === "revisao"));
}

/* ---------- Timeline Inferior ---------- */
function renderTimeline() {
  const h = historiaAtual();
  const strip = $("#tl-strip");
  const btnJuntar = $("#btn-juntar");
  if (!h) {
    $("#tl-summary").textContent = "0 cenas";
    $("#tl-queue").textContent = "Fila livre";
    strip.innerHTML = "";
    btnJuntar.disabled = true;
    return;
  }
  const rec = (dados.receitas || []).find((r) => r.id === h.receita) || { duracao_aprox_s: 2.0 };
  const durTotal = (h.prontas * (rec.duracao_aprox_s || 2.0)).toFixed(1);
  $("#tl-summary").textContent = `${h.prontas} de ${h.total} prontas · ~${durTotal}s editáveis`;

  const qPartes = [];
  if (dados.atual) {
    const ah = dados.historias.find((x) => x.id === dados.atual.historia);
    qPartes.push(`Animando: ${ah ? ah.titulo : ""} #${dados.atual.numero}`);
  }
  if (dados.fila) qPartes.push(`${dados.fila} na fila`);
  if (dados.pausada) qPartes.push("PAUSADA");
  $("#tl-queue").textContent = qPartes.join(" · ") || "Fila livre";

  btnJuntar.disabled = h.prontas < 2;

  const curNum = (cenaAtual() || {}).numero;
  const novaTl = h.id + "|" + h.cenas.map((c) => c.numero).join(",");
  if (novaTl !== tlAssinatura) {
    tlAssinatura = novaTl;
    strip.innerHTML = "";
    for (const c of h.cenas) {
      const n = document.createElement("button");
      n.dataset.num = c.numero;
      n.textContent = c.numero;
      n.title = `Cena ${c.numero} · ${c.titulo}`;
      n.onclick = () => {
        selCena = c.numero;
        modoAB = false;
        atualizarSelecaoGrade();
        renderInspector();
        renderTimeline();
      };
      strip.appendChild(n);
    }
  }
  for (const c of h.cenas) {
    const n = strip.querySelector(`.tl-node[data-num="${CSS.escape(c.numero)}"], button[data-num="${CSS.escape(c.numero)}"]`);
    if (n) n.className = `tl-node ${c.status}` + (c.numero === curNum ? " selected" : "");
  }
}

function renderTudo(forcarGrade = false) {
  if (!dados) return;
  // F8: com os dados na mao, os botoes de acao destravam (eles
  // nascem disabled no HTML para nao aceitarem clique morto).
  for (const b of document.querySelectorAll("[data-precisa-dados]")) {
    b.disabled = false;
  }
  const ativas = historiasAtivas();
  if ((!selHistoria || !ativas.some((h) => h.id === selHistoria)) && ativas.length) {
    selHistoria = ativas[0].id;
    selCena = ativas[0].cenas.length ? ativas[0].cenas[0].numero : null;
  }
  renderMotor();
  renderHistorias();
  renderRevisao();
  renderGrade(forcarGrade);
  renderInspector();
  renderTimeline();
}

/* ---------- Polling Inteligente (nunca mata cliques) ---------- */
let atualSeq = 0;
async function atualizar(forcar = false) {
  const seq = ++atualSeq;
  let novo;
  try {
    // F11: o polling tambem tem timeout.
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 10000);
    let r;
    try {
      r = await fetch("/api/estado", { signal: ctrl.signal });
    } finally {
      clearTimeout(timer);
    }
    if (!r.ok) throw new Error("HTTP " + r.status);
    novo = await r.json();
  } catch (_) {
    // Erro de REDE: so ele alimenta o banner de desconexao (F10).
    erroRedeSeguidos += 1;
    if (erroRedeSeguidos >= 3) {
      $("#conn-banner").classList.remove("hidden");
    }
    return;
  }
  if (seq !== atualSeq) return; // F17: resposta velha nao sobrescreve a nova
  dados = novo;
  erroRedeSeguidos = 0;
  $("#conn-banner").classList.add("hidden");
  try {
    renderTudo(forcar);
  } catch (e) {
    // F10: erro de desenho da tela NAO e erro de rede; o servidor
    // segue no ar e o proximo polling tenta desenhar de novo.
    const b = $("#state-banner");
    if (b) {
      b.textContent = "A tela falhou ao desenhar (" + e.message + "). O servidor segue no ar.";
      b.classList.remove("hidden");
    }
  }
}

/* ---------- Eventos da Barra e Inspetor ---------- */
$("#open-out").onclick = () => apiPost("/api/abrir-pasta", { qual: "saida" });
$("#engine-btn").onclick = () => apiPost("/api/motor/ligar");
$("#engine-retry").onclick = () => {
  $("#engine-log").classList.add("hidden");
  apiPost("/api/motor/ligar");
};
$("#engine-details-btn").onclick = async () => {
  const log = $("#engine-log");
  if (log.classList.contains("hidden")) {
    const r = await fetch("/api/motor/log");
    const d = await r.json();
    log.textContent = d.log || (dados && dados.motor.log_trecho) || "Sem registro ainda.";
    log.classList.remove("hidden");
  } else {
    log.classList.add("hidden");
  }
};

$("#btn-modo-leve").onclick = () => {
  if (semDados()) return;
  const novo = !dados.modo_leve;
  apiPost("/api/config", { modo_leve: novo });
  toast(novo ? "Modo Leve ativado: GPU/CPU com prioridade baixa." : "Modo Leve desativado.");
};

$("#btn-pausar").onclick = () => {
  if (semDados()) return;
  if (dados.pausada) {
    apiPost("/api/fila/retomar");
    toast("Fila retomada.");
  } else {
    apiPost("/api/fila/pausar");
    toast("Fila pausada (termina a cena atual e aguarda).");
  }
};

$("#sel-estilo").onchange = async (e) => {
  const h = historiaAtual();
  if (!h) return;
  await apiPost("/api/historia/config", { historia: h.id, estilo: e.target.value });
  toast("Estilo da história atualizado.");
};
$("#sel-receita").onchange = async (e) => {
  const h = historiaAtual();
  if (!h) return;
  await apiPost("/api/historia/config", { historia: h.id, receita: e.target.value });
  toast("Receita da história atualizada.");
};

for (const b of $("#filters").querySelectorAll(".flt")) {
  b.onclick = () => {
    filtro = b.dataset.f;
    for (const x of $("#filters").querySelectorAll(".flt")) x.classList.remove("on");
    b.classList.add("on");
    renderGrade(true);
  };
}

$("#btn-animar-hist").onclick = async () => {
  if (semDados()) return;
  const h = historiaAtual();
  if (!h) return;
  const res = await apiPost("/api/animar-historia", { historia: h.id });
  if (res.ok) toast(`${res.data.na_fila || 0} cenas colocadas na fila.`);
};

$("#btn-animar-tudo").onclick = () => {
  if (semDados()) return;
  const pend = Number(dados.pendentes_total || 0);
  if (!pend) return;
  confirmar(
    "Animar tudo de uma vez",
    `Colocar todas as ${pend} cenas pendentes de todas as histórias ativas na fila de animação?`,
    async () => {
      const res = await apiPost("/api/animar-tudo");
      if (res.ok) {
        toast(`${res.data.na_fila || 0} cenas de ${res.data.historias || 0} história(s) na fila!`);
      }
    }
  );
};

$("#btn-animar").onclick = async () => {
  if (semDados()) return;
  const h = historiaAtual(), c = cenaAtual();
  if (!h || !c) return;
  // Verificador de risco: advisory. So o nivel ALTO pede uma
  // confirmacao extra antes de enfileirar.
  const d = await analisarRisco(c.movimento, c.prompt);
  if (d && d.nivel === "alto") {
    const termos = (d.achados || []).map((a) => "“" + a.termo + "”").join(", ");
    confirmar(
      "Comando com risco alto de artefato",
      `Este comando tem termos que costumam deformar a animação: ${termos}. ` +
      "O Fernando já rejeitou uma cena por isso. Animar mesmo assim?",
      async () => {
        await apiPost("/api/animar", { historia: h.id, cena: c.numero });
      }
    );
    return;
  }
  apiPost("/api/animar", { historia: h.id, cena: c.numero });
};
$("#btn-cancel").onclick = () => apiPost("/api/cancelar");

$("#btn-aprovar").onclick = () => {
  const h = historiaAtual(), c = cenaAtual();
  if (h && c) acaoRevisao("aprovar", h.id, c.numero);
};
$("#btn-nova-tentativa").onclick = () => {
  const h = historiaAtual(), c = cenaAtual();
  if (h && c) acaoRevisao("nova", h.id, c.numero);
};
$("#btn-rejeitar").onclick = () => {
  const h = historiaAtual(), c = cenaAtual();
  if (h && c) acaoRevisao("rejeitar", h.id, c.numero);
};

$("#btn-edit-cmd").onclick = () => {
  const c = cenaAtual();
  if (!c) return;
  $("#ed-movimento").value = c.movimento || "";
  $("#ed-prompt").value = c.prompt || c.movimento || "";
  const ed = $("#cmd-editor");
  ed.classList.toggle("hidden");
  if (!ed.classList.contains("hidden")) {
    // Abrir o editor ja mostra o veredito do verificador de risco.
    verificarComando($("#ed-movimento").value, $("#ed-prompt").value);
  }
};
$("#ed-verify").onclick = () => {
  verificarComando($("#ed-movimento").value, $("#ed-prompt").value);
};
$("#ed-cancel").onclick = () => $("#cmd-editor").classList.add("hidden");
$("#ed-save").onclick = async () => {
  const h = historiaAtual(), c = cenaAtual();
  if (!h || !c) return;
  await apiPost("/api/cena/comando", {
    historia: h.id,
    cena: c.numero,
    movimento: $("#ed-movimento").value,
    prompt: $("#ed-prompt").value,
  });
  $("#cmd-editor").classList.add("hidden");
  toast("Comando salvo no arquivo da história.");
};

$("#btn-ajustar-toggle").onclick = () => {
  const c = cenaAtual();
  adjMods.clear();
  for (const ch of $("#adj-chips").querySelectorAll(".chip")) ch.classList.remove("on");
  $("#adj-text").value = (c && c.ultimo_ajuste) || "";
  $("#adjust-card").classList.toggle("hidden");
};
$("#adj-cancel").onclick = () => $("#adjust-card").classList.add("hidden");
for (const ch of $("#adj-chips").querySelectorAll(".chip")) {
  ch.onclick = () => {
    const m = ch.dataset.mod;
    if (adjMods.has(m)) { adjMods.delete(m); ch.classList.remove("on"); }
    else { adjMods.add(m); ch.classList.add("on"); }
  };
}
$("#adj-submit").onclick = async () => {
  const h = historiaAtual(), c = cenaAtual();
  if (!h || !c) return;
  const texto = $("#adj-text").value.trim();
  if (!texto && !adjMods.size) {
    toast("Escreva o ajuste ou marque um modificador.");
    return;
  }
  const res = await apiPost("/api/cena/ajustar", {
    historia: h.id,
    cena: c.numero,
    ajuste: texto,
    modificadores: Array.from(adjMods),
  });
  $("#adjust-card").classList.add("hidden");
  toast(res.data.mensagem || "Cena enviada para refazer.");
};

$("#btn-apagar-cena").onclick = () => {
  const h = historiaAtual(), c = cenaAtual();
  if (!h || !c) return;
  confirmar(
    "Apagar animação",
    `Apagar o vídeo pronto da cena ${c.numero} (${c.titulo})? A imagem original da cena continua intacta.`,
    async () => {
      const res = await apiPost("/api/cena/apagar", { historia: h.id, cena: c.numero });
      ultimoVideoUrl = "";
      toast(res.data.mensagem || "Animação apagada.");
    }
  );
};

$("#insp-tech-btn").onclick = () => $("#insp-tech-log").classList.toggle("hidden");

$("#btn-juntar").onclick = async () => {
  if (semDados()) return;
  const h = historiaAtual();
  if (!h) return;
  toast("Juntando cenas prontas...");
  const res = await apiPost("/api/historia/juntar", { historia: h.id });
  toast(res.data.mensagem || "Vídeo completo gerado.", 4500);
};

/* ---------- Player Quadro a Quadro & A/B ---------- */
const vidEl = $("#mon-video");
vidEl.ontimeupdate = () => {
  $("#pl-time").textContent = `${vidEl.currentTime.toFixed(2)}s`;
};
vidEl.onplay = () => { $("#pl-play").textContent = "❚❚"; };
vidEl.onpause = () => { $("#pl-play").textContent = "▶"; };

$("#pl-play").onclick = () => {
  if (modoAB) { modoAB = false; renderInspector(); }
  if (vidEl.paused) vidEl.play(); else vidEl.pause();
};
function stepFrame(dir) {
  if (modoAB) { modoAB = false; renderInspector(); }
  vidEl.pause();
  const h = historiaAtual();
  const step = (h && h.estilo === "papercraft-stopmotion") ? (1 / 12) : (1 / 24);
  vidEl.currentTime = Math.max(0, Math.min(vidEl.duration || 10, vidEl.currentTime + dir * step));
}
$("#pl-prev").onclick = () => stepFrame(-1);
$("#pl-next").onclick = () => stepFrame(1);
$("#pl-ab").onclick = () => {
  modoAB = !modoAB;
  renderInspector();
};

/* ---------- Modal: Upload Nova Historia ---------- */
function abrirModalUpload() {
  uploadModo = null;
  $("#up-selected").classList.add("hidden");
  $("#up-err").classList.add("hidden");
  $("#up-titulo").value = "";
  $("#up-ref").value = "";
  $("#up-zip-label").textContent = "Clique ou arraste o .zip da história aqui";
  $("#up-confirm").disabled = true;

  const uEst = $("#up-estilo"), uRec = $("#up-receita");
  uEst.innerHTML = "";
  uRec.innerHTML = "";
  for (const e of (dados.estilos || [])) {
    const o = document.createElement("option");
    o.value = e.id; o.textContent = e.nome;
    uEst.appendChild(o);
  }
  for (const r of (dados.receitas || [])) {
    const o = document.createElement("option");
    o.value = r.id; o.textContent = r.nome;
    uRec.appendChild(o);
  }
  uRec.value = dados.receita_padrao || "rapida";
  $("#modal-upload").classList.remove("hidden");
}

$("#up-close").onclick = $("#up-cancel").onclick = () => $("#modal-upload").classList.add("hidden");

$("#up-pick-folder").onclick = async () => {
  $("#up-err").classList.add("hidden");
  // Via apiPost: leva o token da sessao (F7) e um timeout longo,
  // porque a janela de escolher pasta pode ficar aberta um tempo.
  const res = await apiPost("/api/escolher-pasta", {}, true, 180000);
  const d = res.data || {};
  if (d.ok && d.pasta) {
    uploadModo = { tipo: "pasta", pasta: d.pasta };
    const box = $("#up-selected");
    box.textContent = "Pasta selecionada: " + d.pasta;
    box.classList.remove("hidden");
    $("#up-confirm").disabled = false;
  }
};

function lerZipArquivo(file) {
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    uploadModo = { tipo: "zip", nome: file.name, b64: reader.result };
    const box = $("#up-selected");
    box.textContent = `ZIP pronto: ${file.name} (${Math.round(file.size / 1024)} KB)`;
    box.classList.remove("hidden");
    $("#up-zip-label").textContent = file.name;
    $("#up-err").classList.add("hidden");
    $("#up-confirm").disabled = false;
  };
  reader.readAsDataURL(file);
}

$("#up-zip-input").onchange = (e) => lerZipArquivo(e.target.files[0]);

const shelf = $("#stories");
shelf.ondragover = (e) => { e.preventDefault(); shelf.classList.add("drag-over"); };
shelf.ondragleave = () => shelf.classList.remove("drag-over");
shelf.ondrop = (e) => {
  e.preventDefault();
  shelf.classList.remove("drag-over");
  const f = e.dataTransfer.files && e.dataTransfer.files[0];
  if (f && f.name.toLowerCase().endsWith(".zip")) {
    abrirModalUpload();
    lerZipArquivo(f);
  }
};

$("#up-confirm").onclick = async () => {
  if (!uploadModo) return;
  $("#up-confirm").disabled = true;
  $("#up-err").classList.add("hidden");
  const meta = {
    titulo: $("#up-titulo").value.trim() || null,
    referencia: $("#up-ref").value.trim() || null,
    estilo: $("#up-estilo").value,
    receita: $("#up-receita").value,
  };
  let res;
  if (uploadModo.tipo === "pasta") {
    res = await apiPost("/api/historia/importar-pasta", { ...meta, pasta: uploadModo.pasta });
  } else {
    res = await apiPost("/api/historia/importar-zip", {
      ...meta, nome: uploadModo.nome, conteudo_b64: uploadModo.b64,
    }, false, 300000);
  }
  if (res.ok) {
    $("#modal-upload").classList.add("hidden");
    selHistoria = res.data.historia;
    selCena = null;
    gridAssinatura = "";
    toast(`História "${res.data.titulo}" importada (${res.data.cenas} cenas).`);
    atualizar(true);
  } else {
    $("#up-err").textContent = res.data.erro || "Falha ao importar história.";
    $("#up-err").classList.remove("hidden");
    $("#up-confirm").disabled = false;
  }
};

/* ---------- Modal: Historias Fechadas ---------- */
$("#btn-arquivadas").onclick = () => {
  const list = $("#arch-list");
  list.innerHTML = "";
  const arch = historiasArquivadas();
  if (!arch.length) {
    list.innerHTML = '<div class="modal-sub">Nenhuma história fechada.</div>';
  }
  for (const h of arch) {
    const item = document.createElement("div");
    item.className = "arch-item";
    item.innerHTML =
      `<div><div style="font-weight:700;font-size:14px"></div>` +
      `<div style="font-size:12px;color:#9c9ca4">${h.prontas} de ${h.total} prontas</div></div>` +
      `<button class="btn-amber small">Reabrir</button>`;
    item.querySelector("div div").textContent = h.titulo;
    item.querySelector("button").onclick = async () => {
      await apiPost("/api/historia/config", { historia: h.id, arquivada: false });
      selHistoria = h.id;
      selCena = null;
      gridAssinatura = "";
      $("#modal-archived").classList.add("hidden");
    };
    list.appendChild(item);
  }
  $("#modal-archived").classList.remove("hidden");
};
$("#arch-close").onclick = () => $("#modal-archived").classList.add("hidden");

/* ---------- Modal Confirmacao ---------- */
$("#conf-no").onclick = () => { $("#modal-confirm").classList.add("hidden"); confirmCallback = null; };
$("#conf-yes").onclick = async () => {
  $("#modal-confirm").classList.add("hidden");
  if (confirmCallback) {
    const fn = confirmCallback;
    confirmCallback = null;
    await fn();
  }
};

/* ---------- Atalhos de Teclado ---------- */
document.addEventListener("keydown", (e) => {
  if (["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName)) return;
  const h = historiaAtual();
  if (!h || !h.cenas.length) return;
  if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
    const idx = h.cenas.findIndex((c) => c.numero === (cenaAtual() || {}).numero);
    const prox = idx + (e.key === "ArrowRight" ? 1 : -1);
    if (prox >= 0 && prox < h.cenas.length) {
      selCena = h.cenas[prox].numero;
      modoAB = false;
      atualizarSelecaoGrade();
      renderInspector();
      renderTimeline();
    }
  } else if (e.key === " " && !$("#player-bar").classList.contains("hidden")) {
    e.preventDefault();
    $("#pl-play").click();
  }
});

atualizar(true);
setInterval(() => atualizar(false), 1200);

/* ---------- Sinal de vida da pagina (F5/F14) ----------
   O servidor so mantem o app vivo enquanto ESTA pagina bater:
   heartbeat com token a cada 5 s, e um aviso ao fechar. Nenhuma
   outra requisicao (nossa ou de fora) alimenta o vigia. */
setInterval(() => {
  fetch("/api/heartbeat", {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-PV-Token": PV_TOKEN },
    body: "{}",
  }).catch(() => {});
}, 5000);
window.addEventListener("pagehide", () => {
  try {
    navigator.sendBeacon("/api/adeus",
      JSON.stringify({ _token: PV_TOKEN }));
  } catch (_) {}
});
