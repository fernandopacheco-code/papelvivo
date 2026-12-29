const PV_TOKEN = ((document.querySelector('meta[name="pv-token"]') || {}).content) || "";

/* Sinal de vida da pagina. O servidor so mantem o app vivo enquanto
   esta pagina bater: heartbeat com token a cada 5 s, e um aviso ao
   fechar. */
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

let projetoId = null;
let textoConferido = null;
let ultimoOk = false;
let ultimoRel = null;

function el(tag, texto, classe) {
  const n = document.createElement(tag);
  if (classe) n.className = classe;
  if (texto != null) n.textContent = texto;
  return n;
}

function limpar(nodo) {
  while (nodo.firstChild) nodo.removeChild(nodo.firstChild);
}

function api(caminho, opcoes) {
  const opts = opcoes || {};
  const init = {
    method: opts.method || "GET",
    headers: {
      "Content-Type": "application/json",
      "X-PV-Token": PV_TOKEN,
    },
  };
  if (opts.body) init.body = JSON.stringify(opts.body);
  return fetch(caminho, init).then((r) => r.json());
}

function segundos(n) {
  if (typeof n !== "number" || !isFinite(n)) return String(n == null ? "" : n);
  return n.toFixed(3).replace(/0+$/, "").replace(/\.$/, "");
}

function formatar(item) {
  return (item.arquivo || "roteiro.md") + ":" + item.linha + ": " + item.mensagem;
}

function atualizarGuardar() {
  const texto = document.getElementById("roteiro").value;
  const mudou = textoConferido !== null && texto !== textoConferido;
  document.getElementById("sujo").textContent = mudou
    ? "O texto mudou. Conferir de novo antes de guardar."
    : "";
  document.getElementById("guardar").disabled = !ultimoOk || mudou || textoConferido === null;
}

function mostrar(rel) {
  const raiz = document.getElementById("resultado");
  limpar(raiz);
  if (rel.erro && !rel.erros && !rel.plano) {
    raiz.appendChild(el("p", rel.erro));
    return;
  }
  const erros = rel.erros || [];
  const avisos = rel.avisos || [];
  raiz.appendChild(el("h3", erros.length ? "Erros" : "Sem erros"));
  if (!erros.length) {
    raiz.appendChild(el("p", "A conta do arquivo fecha."));
  } else {
    erros.forEach((item) => raiz.appendChild(el("p", formatar(item), "erro")));
  }
  if (avisos.length) {
    raiz.appendChild(el("h3", "Avisos"));
    avisos.forEach((item) => raiz.appendChild(el("p", formatar(item), "aviso")));
  }
  const plano = rel.plano;
  if (!plano || !plano.totais) return;
  const t = plano.totais;
  raiz.appendChild(el("h3", "Totais"));
  raiz.appendChild(el("p", [
    (t.cenas || 0) + " cenas",
    (t.poses || 0) + " poses",
    (t.exibicoes || 0) + " exibições",
    (t.quadros || 0) + " quadros",
    segundos(t.duracao_s) + " segundos",
  ].join(", ")));
  (plano.cenas || []).forEach((cena) => {
    const sec = document.createElement("section");
    sec.appendChild(el("h3", "Cena " + cena.numero + ". " + (cena.titulo || "")));
    sec.appendChild(el("p", "risco " + (cena.risco_mao || "")));
    sec.appendChild(el("p", [
      (cena.total_poses || 0) + " poses",
      (cena.exibicoes || 0) + " exibições",
      (cena.quadros || 0) + " quadros",
      segundos(cena.duracao_s) + " segundos",
    ].join(", ")));
    (cena.sequencias || []).forEach((seq) => {
      sec.appendChild(el("h4", "Sequência " + seq.numero + " " + (seq.nome || "")));
      const reps = seq.repeticoes || 0;
      sec.appendChild(el("p", [
        seq.personagem || "",
        seq.corpo || "",
        seq.cadencia || "",
        "ciclo " + (seq.ciclo || ""),
        reps + (reps === 1 ? " repetição" : " repetições"),
        "risco " + (seq.risco || ""),
      ].join(", ")));
      sec.appendChild(el("p", (seq.total_poses || 0) + " poses, " + (seq.exibicoes || 0) + " exibições"));
      const frag = document.createDocumentFragment();
      (seq.poses || []).forEach((pose) => {
        frag.appendChild(el("p",
          pose.indice + "  " + (pose.frase || "") + "  " + pose.quadros + " quadros  linha " + pose.linha,
          "pose"));
      });
      sec.appendChild(frag);
    });
    raiz.appendChild(sec);
  });
}

function marcarAberto() {
  const botoes = document.querySelectorAll("#projetos button");
  for (let i = 0; i < botoes.length; i++) {
    botoes[i].className = botoes[i].getAttribute("data-id") === projetoId ? "aberto" : "";
  }
}

function carregarLista() {
  return api("/api/projetos").then((rel) => {
    const lista = document.getElementById("projetos");
    limpar(lista);
    const itens = (rel && rel.projetos) || [];
    if (!itens.length) {
      lista.appendChild(el("li", "Nenhum projeto ainda."));
      return;
    }
    itens.forEach((p) => {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("data-id", p.id);
      btn.appendChild(el("span", p.titulo));
      btn.appendChild(el("span", p.estado, "estado"));
      btn.addEventListener("click", () => abrir(p.id));
      li.appendChild(btn);
      lista.appendChild(li);
    });
    marcarAberto();
  }).catch(() => {
    document.getElementById("criar-erro").textContent = "Nao foi possivel falar com o servidor.";
  });
}

function abrir(id) {
  projetoId = id;
  return api("/api/projetos/" + encodeURIComponent(id)).then((rel) => {
    if (!rel || !rel.ok) {
      document.getElementById("estado-acao").textContent = (rel && rel.erro) || "Projeto nao encontrado.";
      return;
    }
    const projeto = rel.projeto;
    document.getElementById("editor").hidden = false;
    document.getElementById("projeto-titulo").textContent = projeto.titulo || "";
    document.getElementById("projeto-estado").textContent = projeto.estado || "";
    document.getElementById("roteiro").value = projeto.roteiro || "";
    textoConferido = null;
    ultimoOk = false;
    ultimoRel = null;
    limpar(document.getElementById("resultado"));
    document.getElementById("sujo").textContent = "";
    document.getElementById("estado-acao").textContent = "";
    document.getElementById("guardar").disabled = true;
    marcarAberto();
  });
}

function conferir() {
  if (!projetoId) return;
  const texto = document.getElementById("roteiro").value;
  document.getElementById("estado-acao").textContent = "Conferindo.";
  api("/api/projetos/" + encodeURIComponent(projetoId) + "/conferir", {
    method: "POST",
    body: { texto: texto },
  }).then((rel) => {
    textoConferido = texto;
    ultimoRel = rel;
    ultimoOk = !!(rel && rel.ok);
    mostrar(rel || {});
    document.getElementById("projeto-estado").textContent = "aguardando conferência";
    document.getElementById("estado-acao").textContent = ultimoOk
      ? "Conferência sem erro."
      : "A conferência achou erro.";
    atualizarGuardar();
    return carregarLista();
  }).catch(() => {
    document.getElementById("estado-acao").textContent = "Nao foi possivel falar com o servidor.";
  });
}

function guardar() {
  if (!projetoId || !ultimoOk) return;
  const cenas = (ultimoRel && ultimoRel.plano && ultimoRel.plano.cenas) || [];
  let confirmar = false;
  if (cenas.some((c) => c.risco_mao === "alto")) {
    confirmar = window.confirm("Ha risco alto. O roteiro nao sera alterado. Guardar o plano mesmo assim?");
    if (!confirmar) return;
  }
  document.getElementById("estado-acao").textContent = "Guardando o plano.";
  api("/api/projetos/" + encodeURIComponent(projetoId) + "/plano", {
    method: "POST",
    body: { confirmar: confirmar },
  }).then((rel) => {
    if (!rel || rel.precisa_confirmacao || !rel.ok) {
      if (rel && rel.erros) mostrar(rel);
      ultimoOk = !!(rel && rel.ok);
      atualizarGuardar();
      document.getElementById("estado-acao").textContent = "O plano nao foi gravado.";
      return;
    }
    document.getElementById("projeto-estado").textContent = "plano guardado";
    document.getElementById("estado-acao").textContent =
      "Plano guardado. A fila de geração não entrou neste passo. Nada foi enviado ao motor.";
    return carregarLista();
  }).catch(() => {
    document.getElementById("estado-acao").textContent = "Nao foi possivel falar com o servidor.";
  });
}

function iniciar() {
  document.getElementById("criar").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const titulo = document.getElementById("titulo").value.trim();
    const erro = document.getElementById("criar-erro");
    if (!titulo) {
      erro.textContent = "Falta o título.";
      return;
    }
    erro.textContent = "";
    api("/api/projetos", { method: "POST", body: { titulo: titulo } }).then((rel) => {
      if (!rel || !rel.ok) {
        erro.textContent = (rel && rel.erro) || "Nao criou o projeto.";
        return;
      }
      document.getElementById("titulo").value = "";
      return carregarLista().then(() => abrir(rel.projeto.id));
    }).catch(() => {
      erro.textContent = "Nao foi possivel falar com o servidor.";
    });
  });
  document.getElementById("arquivo").addEventListener("change", () => {
    const input = document.getElementById("arquivo");
    const arquivo = input.files && input.files[0];
    if (!arquivo) return;
    const leitor = new FileReader();
    leitor.onload = () => {
      document.getElementById("roteiro").value = String(leitor.result || "");
      atualizarGuardar();
    };
    leitor.onerror = () => {
      document.getElementById("estado-acao").textContent = "Nao leu o arquivo.";
    };
    leitor.readAsText(arquivo, "UTF-8");
  });
  document.getElementById("roteiro").addEventListener("input", atualizarGuardar);
  document.getElementById("conferir").addEventListener("click", conferir);
  document.getElementById("guardar").addEventListener("click", guardar);
  carregarLista();
}

try {
  iniciar();
} catch (e) {
  document.body.appendChild(el("p", "A conferência não abriu: " + e));
}
