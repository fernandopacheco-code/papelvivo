# -*- coding: utf-8 -*-
"""Estado de um projeto em estado.sqlite.

WAL, synchronous FULL, busy_timeout de 5 s. Uma thread escreve. Quem
le abre outra conexao. Este trabalhador so aplica comando de estado:
nao chama o motor e nao puxa geracao.

Toda sequencia do plano vira linha. Pose ruim volta sozinha para
na_fila; as outras poses nao mudam.
"""
import os
import queue
import secrets
import shutil
import sqlite3
import threading
from datetime import datetime, timedelta

_ESTADOS_POSE = ("nova", "na_fila", "gerando", "gerada", "invalida", "erro")
_LEASE = timedelta(minutes=20)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS projeto (
    id TEXT PRIMARY KEY,
    pasta TEXT NOT NULL,
    titulo TEXT NOT NULL,
    arquivado INTEGER NOT NULL DEFAULT 0,
    roteiro_mtime REAL
);
CREATE TABLE IF NOT EXISTS cena (
    numero INTEGER PRIMARY KEY,
    titulo TEXT NOT NULL,
    estado TEXT NOT NULL,
    risco_mao TEXT NOT NULL,
    duracao_s REAL NOT NULL,
    total_poses INTEGER NOT NULL,
    aprovada INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sequencia (
    id TEXT PRIMARY KEY,
    cena INTEGER NOT NULL,
    ordem INTEGER NOT NULL,
    numero TEXT NOT NULL,
    nome TEXT NOT NULL,
    personagem TEXT NOT NULL,
    corpo TEXT NOT NULL,
    estado TEXT NOT NULL,
    cadencia TEXT NOT NULL,
    ciclo TEXT NOT NULL,
    repeticoes INTEGER NOT NULL,
    aprovada INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS pose (
    id TEXT PRIMARY KEY,
    sequencia TEXT NOT NULL,
    indice INTEGER NOT NULL,
    parent_id TEXT,
    deslocamento TEXT NOT NULL,
    quadros INTEGER NOT NULL,
    gera INTEGER NOT NULL,
    seed INTEGER,
    arquivo TEXT,
    estado TEXT NOT NULL,
    prompt_id TEXT,
    frase TEXT NOT NULL,
    linha INTEGER,
    ajuste TEXT,
    vai_ser_refeita INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS job (
    pose_id TEXT PRIMARY KEY,
    estado TEXT NOT NULL,
    lease_ate TEXT,
    tentativas INTEGER NOT NULL DEFAULT 0,
    erro TEXT
);
"""


class ErroEstado(Exception):
    pass


def apagar(pasta):
    base = os.path.join(pasta, "estado.sqlite")
    for caminho in (base, base + "-wal", base + "-shm"):
        try:
            if os.path.exists(caminho):
                os.remove(caminho)
        except OSError:
            pass


def _id_pose(cena, seq, indice):
    return "c%02d-s%02d-p%03d" % (int(cena), int(seq), int(indice))


def _seq_ordem(numero):
    texto = str(numero or "")
    if "." in texto:
        return int(texto.split(".", 1)[1])
    return int(texto)


def _derivar_poses(estados, aprovada):
    if not estados:
        return "pronta"
    if any(e == "erro" for e in estados):
        return "erro"
    if any(e == "gerando" for e in estados):
        return "gerando"
    if any(e in ("na_fila", "invalida") for e in estados):
        return "na_fila"
    if any(e == "nova" for e in estados):
        return "nova"
    if aprovada:
        return "pronta"
    return "revisao"


def _derivar_cena(estados):
    if not estados:
        return "nova"
    if any(e == "erro" for e in estados):
        return "erro"
    if any(e == "gerando" for e in estados):
        return "gerando"
    if any(e == "na_fila" for e in estados):
        return "na_fila"
    if any(e == "nova" for e in estados):
        return "nova"
    if any(e == "revisao" for e in estados):
        return "revisao"
    if all(e == "pronta" for e in estados):
        return "pronta"
    return "nova"


def _recalcular(con):
    sequencias = con.execute(
        "SELECT id, aprovada FROM sequencia ORDER BY cena, ordem"
    ).fetchall()
    for seq in sequencias:
        linhas = con.execute(
            "SELECT estado FROM pose WHERE sequencia=? AND gera=1 ORDER BY indice",
            (seq["id"],),
        ).fetchall()
        estados = [linha["estado"] for linha in linhas]
        if not estados or any(e != "gerada" for e in estados):
            con.execute("UPDATE sequencia SET aprovada=0 WHERE id=?", (seq["id"],))
            aprovada = 0
        else:
            aprovada = seq["aprovada"]
        con.execute(
            "UPDATE sequencia SET estado=? WHERE id=?",
            (_derivar_poses(estados, aprovada), seq["id"]),
        )
    cenas = con.execute("SELECT numero FROM cena ORDER BY numero").fetchall()
    for cena in cenas:
        linhas = con.execute(
            "SELECT estado FROM sequencia WHERE cena=? ORDER BY ordem",
            (cena["numero"],),
        ).fetchall()
        estado = _derivar_cena([linha["estado"] for linha in linhas])
        if estado != "pronta":
            con.execute("UPDATE cena SET aprovada=0 WHERE numero=?", (cena["numero"],))
        con.execute(
            "UPDATE cena SET estado=? WHERE numero=?",
            (estado, cena["numero"]),
        )


def _job(con, pose_id, estado, lease_ate=None, erro=None, soma_tentativa=False):
    atual = con.execute("SELECT tentativas FROM job WHERE pose_id=?", (pose_id,)).fetchone()
    tentativas = (atual["tentativas"] if atual else 0) + (1 if soma_tentativa else 0)
    con.execute(
        """
        INSERT INTO job (pose_id, estado, lease_ate, tentativas, erro)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(pose_id) DO UPDATE SET
            estado=excluded.estado,
            lease_ate=excluded.lease_ate,
            tentativas=excluded.tentativas,
            erro=excluded.erro
        """,
        (pose_id, estado, lease_ate, tentativas, erro),
    )


class Estado:
    """Uma pasta, uma thread escritora."""

    def __init__(self, pasta):
        self.pasta = os.path.abspath(pasta)
        self.caminho = os.path.join(self.pasta, "estado.sqlite")
        self._fila = queue.Queue()
        self._pronto = threading.Event()
        self._erro_abertura = None
        self._fechado = False
        self._thread = threading.Thread(
            target=self._loop, name="papelvivo-estado", daemon=True,
        )
        self._thread.start()
        if not self._pronto.wait(timeout=5):
            raise ErroEstado("o escritor do estado nao abriu")
        if self._erro_abertura is not None:
            raise self._erro_abertura
        self._chamar(self._retomar)

    def _loop(self):
        con = None
        try:
            os.makedirs(self.pasta, exist_ok=True)
            con = sqlite3.connect(self.caminho, timeout=5)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=FULL")
            con.execute("PRAGMA busy_timeout=5000")
            con.executescript(_SCHEMA)
            con.commit()
        except Exception as e:
            self._erro_abertura = e
            self._pronto.set()
            if con is not None:
                con.close()
            return
        self._pronto.set()
        while True:
            item = self._fila.get()
            if item is None:
                try:
                    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                con.close()
                return
            fn, args, caixa = item
            try:
                con.execute("BEGIN IMMEDIATE")
                resultado = fn(con, *args)
                con.commit()
                caixa.put((True, resultado))
            except Exception as e:
                try:
                    con.rollback()
                except sqlite3.Error:
                    pass
                caixa.put((False, e))

    def _chamar(self, fn, *args):
        if self._fechado:
            raise ErroEstado("estado fechado")
        caixa = queue.Queue()
        self._fila.put((fn, args, caixa))
        ok, valor = caixa.get(timeout=10)
        if not ok:
            raise valor
        return valor

    def fechar(self):
        """Fecha o arquivo como um processo que morreu: nao altera estados."""
        if self._fechado:
            return
        self._fechado = True
        self._fila.put(None)
        self._thread.join(timeout=5)

    def pragmas(self):
        def _ler(con):
            return {
                "journal_mode": con.execute("PRAGMA journal_mode").fetchone()[0],
                "synchronous": con.execute("PRAGMA synchronous").fetchone()[0],
                "busy_timeout": con.execute("PRAGMA busy_timeout").fetchone()[0],
            }
        return self._chamar(_ler)

    def materializar(self, plano, roteiro_mtime=None):
        return self._chamar(
            self._materializar,
            plano or {},
            roteiro_mtime,
            os.path.basename(self.pasta),
            self.pasta,
        )

    def marcar_pose(self, pose_id, estado, erro=None):
        if estado not in _ESTADOS_POSE:
            raise ErroEstado("estado de pose desconhecido: %s" % estado)
        return self._chamar(self._marcar, pose_id, estado, erro)

    def enfileirar_cena(self, numero):
        return self._chamar(self._enfileirar, int(numero))

    def aprovar_sequencia(self, numero):
        return self._chamar(self._aprovar_sequencia, str(numero))

    def aprovar_cena(self, numero):
        return self._chamar(self._aprovar_cena, int(numero))

    def refazer(self, pose_id, ajuste=None):
        return self._chamar(self._refazer, pose_id, ajuste)

    def visao(self):
        return self._chamar(self._visao)

    def ler(self):
        """Leitura por outra conexao, para a tela nao usar a do escritor."""
        con = sqlite3.connect(self.caminho, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            con.execute("PRAGMA busy_timeout=5000")
            con.execute("PRAGMA query_only=ON")
            return self._montar_visao(con)
        finally:
            con.close()

    @staticmethod
    def _retomar(con):
        linhas = con.execute(
            "SELECT id FROM pose WHERE estado IN ('gerando', 'invalida')"
        ).fetchall()
        for linha in linhas:
            con.execute(
                "UPDATE pose SET estado='na_fila', prompt_id=NULL WHERE id=?",
                (linha["id"],),
            )
            _job(con, linha["id"], "na_fila", None, None)
        if linhas:
            _recalcular(con)
        return len(linhas)

    @staticmethod
    def _materializar(con, plano, roteiro_mtime, slug, pasta):
        con.execute("DELETE FROM job")
        con.execute("DELETE FROM pose")
        con.execute("DELETE FROM sequencia")
        con.execute("DELETE FROM cena")
        con.execute("DELETE FROM projeto")
        titulo = plano.get("titulo") or ""
        con.execute(
            "INSERT INTO projeto (id, pasta, titulo, arquivado, roteiro_mtime) VALUES (?, ?, ?, 0, ?)",
            (slug, pasta, titulo, roteiro_mtime),
        )
        for cena in plano.get("cenas") or []:
            numero = int(cena.get("numero"))
            con.execute(
                """
                INSERT INTO cena (numero, titulo, estado, risco_mao, duracao_s, total_poses, aprovada)
                VALUES (?, ?, 'nova', ?, ?, ?, 0)
                """,
                (
                    numero,
                    cena.get("titulo") or "",
                    cena.get("risco_mao") or "",
                    float(cena.get("duracao_s") or 0),
                    int(cena.get("total_poses") or 0),
                ),
            )
            anterior = None
            for seq in cena.get("sequencias") or []:
                ordem = _seq_ordem(seq.get("numero"))
                seq_id = str(seq.get("numero"))
                con.execute(
                    """
                    INSERT INTO sequencia (
                        id, cena, ordem, numero, nome, personagem, corpo, estado,
                        cadencia, ciclo, repeticoes, aprovada
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'nova', ?, ?, ?, 0)
                    """,
                    (
                        seq_id,
                        numero,
                        ordem,
                        seq_id,
                        seq.get("nome") or "",
                        seq.get("personagem") or "",
                        seq.get("corpo") or "",
                        seq.get("cadencia") or "twos",
                        seq.get("ciclo") or "nenhum",
                        int(seq.get("repeticoes") or 1),
                    ),
                )
                for pose in seq.get("poses") or []:
                    indice = int(pose.get("indice"))
                    gera = 1 if pose.get("gera") else 0
                    pid = _id_pose(numero, ordem, indice)
                    con.execute(
                        """
                        INSERT INTO pose (
                            id, sequencia, indice, parent_id, deslocamento, quadros,
                            gera, seed, arquivo, estado, prompt_id, frase, linha,
                            ajuste, vai_ser_refeita
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, NULL, ?, ?, NULL, 0)
                        """,
                        (
                            pid,
                            seq_id,
                            indice,
                            anterior,
                            pose.get("deslocamento") or "",
                            int(pose.get("quadros") or 0),
                            gera,
                            "poses/%s.png" % pid,
                            "gerada" if not gera else "nova",
                            pose.get("frase") or "",
                            pose.get("linha"),
                        ),
                    )
                    anterior = pid
        _recalcular(con)
        return True

    @staticmethod
    def _marcar(con, pose_id, estado, erro):
        pose = con.execute("SELECT * FROM pose WHERE id=?", (pose_id,)).fetchone()
        if pose is None:
            raise ErroEstado("pose ausente: %s" % pose_id)
        lease = None
        if estado == "gerando":
            lease = (datetime.now().astimezone() + _LEASE).isoformat(timespec="seconds")
        aviso_limpo = ""
        if estado == "gerada":
            con.execute(
                """
                UPDATE pose
                SET estado=?, prompt_id=NULL, vai_ser_refeita=0, ajuste=NULL
                WHERE id=?
                """,
                (estado, pose_id),
            )
        else:
            con.execute("UPDATE pose SET estado=? WHERE id=?", (estado, pose_id))
            aviso_limpo = pose["ajuste"]
        _job(con, pose_id, estado, lease, erro)
        _recalcular(con)
        return {"id": pose_id, "estado": estado, "ajuste": aviso_limpo}

    @staticmethod
    def _enfileirar(con, numero):
        cena = con.execute("SELECT * FROM cena WHERE numero=?", (numero,)).fetchone()
        if cena is None:
            raise ErroEstado("cena ausente: %s" % numero)
        sequencias = con.execute(
            "SELECT * FROM sequencia WHERE cena=? ORDER BY ordem",
            (numero,),
        ).fetchall()
        for seq in sequencias:
            if seq["estado"] == "pronta":
                continue
            if seq["estado"] == "revisao":
                return {"enfileirada": None, "motivo": "sequencia em revisao"}
            ativa = con.execute(
                """
                SELECT id FROM pose
                WHERE sequencia=? AND gera=1 AND estado IN ('na_fila', 'gerando')
                """,
                (seq["id"],),
            ).fetchone()
            if ativa:
                return {"enfileirada": ativa["id"], "motivo": "ja havia pose em trabalho"}
            alvo = con.execute(
                """
                SELECT id FROM pose
                WHERE sequencia=? AND gera=1 AND estado IN ('nova', 'erro', 'invalida')
                ORDER BY indice
                LIMIT 1
                """,
                (seq["id"],),
            ).fetchone()
            if alvo is None:
                continue
            con.execute("UPDATE pose SET estado='na_fila' WHERE id=?", (alvo["id"],))
            _job(con, alvo["id"], "na_fila", None, None)
            _recalcular(con)
            return {"enfileirada": alvo["id"], "motivo": ""}
        return {"enfileirada": None, "motivo": "nada por fazer"}

    @staticmethod
    def _aprovar_sequencia(con, numero):
        seq = con.execute("SELECT * FROM sequencia WHERE id=?", (numero,)).fetchone()
        if seq is None:
            raise ErroEstado("sequencia ausente: %s" % numero)
        pendente = con.execute(
            """
            SELECT id FROM pose
            WHERE sequencia=? AND gera=1 AND estado!='gerada'
            """,
            (numero,),
        ).fetchone()
        if pendente is not None:
            return False
        con.execute("UPDATE sequencia SET aprovada=1 WHERE id=?", (numero,))
        _recalcular(con)
        return True

    @staticmethod
    def _aprovar_cena(con, numero):
        cena = con.execute("SELECT * FROM cena WHERE numero=?", (numero,)).fetchone()
        if cena is None:
            raise ErroEstado("cena ausente: %s" % numero)
        aberta = con.execute(
            "SELECT id FROM sequencia WHERE cena=? AND estado!='pronta'",
            (numero,),
        ).fetchone()
        if aberta is not None:
            return False
        con.execute("UPDATE cena SET aprovada=1 WHERE numero=?", (numero,))
        _recalcular(con)
        return True

    def _refazer(self, con, pose_id, ajuste):
        pose = con.execute("SELECT * FROM pose WHERE id=?", (pose_id,)).fetchone()
        if pose is None:
            raise ErroEstado("pose ausente: %s" % pose_id)
        if not pose["gera"]:
            raise ErroEstado("pose sem geracao nao se refaz: %s" % pose_id)
        self._guardar_tentativa(pose)
        seed = secrets.randbits(31)
        con.execute(
            """
            UPDATE pose
            SET estado='na_fila', seed=?, prompt_id=NULL,
                vai_ser_refeita=1, ajuste=?
            WHERE id=?
            """,
            (seed, ajuste if ajuste else "vai ser refeita", pose_id),
        )
        _job(con, pose_id, "na_fila", None, None, soma_tentativa=True)
        _recalcular(con)
        return {"id": pose_id, "seed": seed}

    def _guardar_tentativa(self, pose):
        relativo = pose["arquivo"] or ""
        origem = os.path.join(self.pasta, *relativo.split("/")) if relativo else ""
        if not origem or not os.path.isfile(origem):
            return
        destino_dir = os.path.join(self.pasta, "tentativas")
        os.makedirs(destino_dir, exist_ok=True)
        semente = pose["seed"] if pose["seed"] is not None else "sem"
        nome = "%s-seed%s%s" % (
            pose["id"], semente, os.path.splitext(origem)[1] or ".png",
        )
        shutil.copy2(origem, os.path.join(destino_dir, nome))

    @staticmethod
    def _visao(con):
        return Estado._montar_visao(con)

    @staticmethod
    def _montar_visao(con):
        projeto = con.execute("SELECT * FROM projeto").fetchone()
        cenas = []
        for cena in con.execute("SELECT * FROM cena ORDER BY numero"):
            sequencias = []
            for seq in con.execute(
                "SELECT * FROM sequencia WHERE cena=? ORDER BY ordem",
                (cena["numero"],),
            ):
                poses = []
                for pose in con.execute(
                    "SELECT * FROM pose WHERE sequencia=? ORDER BY indice",
                    (seq["id"],),
                ):
                    poses.append({
                        "id": pose["id"],
                        "indice": pose["indice"],
                        "parent_id": pose["parent_id"],
                        "deslocamento": pose["deslocamento"],
                        "quadros": pose["quadros"],
                        "gera": bool(pose["gera"]),
                        "seed": pose["seed"],
                        "arquivo": pose["arquivo"],
                        "estado": pose["estado"],
                        "frase": pose["frase"],
                        "linha": pose["linha"],
                        "ajuste": pose["ajuste"],
                        "vai_ser_refeita": bool(pose["vai_ser_refeita"]),
                    })
                sequencias.append({
                    "id": seq["id"],
                    "numero": seq["numero"],
                    "nome": seq["nome"],
                    "personagem": seq["personagem"],
                    "corpo": seq["corpo"],
                    "estado": seq["estado"],
                    "cadencia": seq["cadencia"],
                    "ciclo": seq["ciclo"],
                    "repeticoes": seq["repeticoes"],
                    "aprovada": bool(seq["aprovada"]),
                    "poses": poses,
                })
            cenas.append({
                "numero": cena["numero"],
                "titulo": cena["titulo"],
                "estado": cena["estado"],
                "risco_mao": cena["risco_mao"],
                "duracao_s": cena["duracao_s"],
                "total_poses": cena["total_poses"],
                "aprovada": bool(cena["aprovada"]),
                "sequencias": sequencias,
            })
        return {
            "titulo": projeto["titulo"] if projeto else "",
            "roteiro_mtime": projeto["roteiro_mtime"] if projeto else None,
            "cenas": cenas,
        }


def abrir(pasta):
    return Estado(pasta)


def materializar_pasta(pasta, plano, roteiro_mtime=None):
    est = abrir(pasta)
    try:
        est.materializar(plano, roteiro_mtime)
    finally:
        est.fechar()
