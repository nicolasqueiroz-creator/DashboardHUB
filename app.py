import streamlit as st
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlparse, quote
from concurrent.futures import ThreadPoolExecutor, as_completed
import math
import base64
import json
import hmac
from html import escape as _escapar_html
import logging
import secrets as _secrets
import requests
import re
import time
import csv
import unicodedata
import hashlib
import uuid
import threading
import os
from io import StringIO, BytesIO
from textwrap import dedent

try:
    from supabase import create_client
except Exception:
    create_client = None

try:
    import openpyxl
except Exception:
    openpyxl = None

try:
    import pandas as pd
except Exception:
    pd = None

st.set_page_config(
    page_title="Dashboard de Hubs Shopee",
    page_icon="🛍️",
    layout="wide",
    initial_sidebar_state="collapsed"
)

BASE_DIR = Path(__file__).parent
LOGO_PATH = BASE_DIR / "shopee_logo.png"
CSS_PATH = BASE_DIR / "style.css"
STATE_PATH = BASE_DIR / "dashboard_state.json"
ROTAS_CACHE_PATH = BASE_DIR / "rotas_cache.json"
USERS_PATH = BASE_DIR / "usuarios.json"
PENDING_USERS_PATH = BASE_DIR / "cadastros_pendentes.json"
SESSIONS_PATH = BASE_DIR / "sessoes.json"

HUBS = ["LPE-02", "LPE-03", "LPE-07", "LPE-11", "LPE-12", "LPE-15"]
FUSO_BRASIL = ZoneInfo("America/Recife")

SUPABASE_URL = st.secrets.get("SUPABASE_URL", "")
SUPABASE_KEY = st.secrets.get("SUPABASE_KEY", "")
SUPABASE_TABLE_HUBS = "hubs_status"
SUPABASE_TABLE_ROTAS = "rotas_cache"
SUPABASE_TABLE_USUARIOS = "usuarios"
SUPABASE_TABLE_PENDENTES = "cadastros_pendentes"
SUPABASE_TABLE_SESSOES = "sessoes"
SUPABASE_TABLE_HISTORICO_DRIVER = "historico_driver"
SUPABASE_TABLE_FECHAMENTO_DRIVER = "historico_fechamento_driver"
FECHAMENTO_AUTO_HORA = 23
FECHAMENTO_AUTO_MINUTO = 50

_logger = logging.getLogger("dashboard_hubs")


def safe_log(msg):
    _logger.info(msg)
    try:
        st.session_state.terminal.append(f"> {msg}")
    except Exception:
        pass


NIVEIS_AVISO = {"erro": "🔴", "aviso": "🟠", "info": "🔵"}


def registrar_aviso(area, msg, hub=None, nivel="erro", dica=None):
    """
    Ponto único para registrar problemas. Vai para o log do servidor e para o painel da tela.
    - area: agrupa no painel (ex.: "Salvamento", "Login", "Atualização", "Fechamento").
    - Mensagens iguais (mesma área, hub e texto) não se repetem: só aumenta o contador.
    - Seguro para chamar de qualquer lugar; nunca levanta exceção.
    """
    texto = str(msg)[:500]
    _logger.log(logging.ERROR if nivel == "erro" else logging.WARNING, "[%s] %s %s", area, hub or "", texto)
    try:
        agora_txt = datetime.now(FUSO_BRASIL).strftime("%d/%m %H:%M:%S")
        itens = st.session_state.setdefault("_erros_persistencia", [])
        chave = (area, hub or "", texto[:200])
        for item in itens:
            if item.get("chave") == chave:
                item["vezes"] = item.get("vezes", 1) + 1
                item["quando"] = agora_txt
                if nivel == "erro":
                    item["nivel"] = "erro"
                return
        itens.append({
            "chave": chave, "area": area, "hub": hub or "", "nivel": nivel,
            "erro": texto, "dica": dica or "", "quando": agora_txt, "vezes": 1,
        })
        del itens[:-50]
    except Exception:
        pass  # sem contexto do Streamlit (thread de trabalho): o log do servidor já guardou


def registrar_erro_persistencia(msg, hub=None):
    """Compatibilidade: erros de gravação/leitura de dados."""
    registrar_aviso("Salvamento", msg, hub=hub, nivel="erro",
                    dica="Confira a conexão, as tabelas e a chave do Supabase.")


def supabase_configurado():
    return bool(create_client and SUPABASE_URL and SUPABASE_KEY)


@st.cache_resource(show_spinner=False)
def _criar_cliente_supabase(url, key):
    return create_client(url, key)


def get_supabase():
    if not supabase_configurado():
        return None
    try:
        return _criar_cliente_supabase(SUPABASE_URL, SUPABASE_KEY)
    except Exception as e:
        registrar_erro_persistencia(f"Não foi possível criar o cliente Supabase: {e}")
        return None


def avisar_resultado_salvamento(ok, o_que="Configurações"):
    """Mostra o resultado REAL do salvamento (antes o app sempre dizia 'salvo na nuvem')."""
    if ok and supabase_configurado():
        st.success(f"{o_que} salvas na nuvem.")
    elif ok:
        st.warning(f"{o_que} salvas apenas neste servidor (Supabase não configurado).")
    else:
        st.error(f"{o_que} NÃO foram salvas na nuvem. Seus dados podem se perder ao recarregar.")
        erros = st.session_state.get("_erros_persistencia", [])
        if erros:
            st.caption(f"Último erro: {erros[-1]['erro']}")


def mostrar_alerta_persistencia(hub=None):
    """Painel único de problemas, agrupado por área. Aparece na home e no dashboard dos hubs."""
    if not supabase_configurado():
        st.warning("⚠️ Supabase não configurado: os dados ficam só neste servidor e podem ser perdidos em reinícios.")

    itens = st.session_state.get("_erros_persistencia", [])
    if hub:
        itens = [i for i in itens if not i.get("hub") or i.get("hub") == hub]
    if not itens:
        return

    qtd_erros = sum(1 for i in itens if i.get("nivel") == "erro")
    qtd_avisos = len(itens) - qtd_erros
    partes = []
    if qtd_erros:
        partes.append(f"{qtd_erros} erro(s)")
    if qtd_avisos:
        partes.append(f"{qtd_avisos} aviso(s)")
    icone = "🔴" if qtd_erros else "🟠"

    with st.expander(f"{icone} Problemas registrados: {' e '.join(partes)} — clique para ver", expanded=False):
        areas = {}
        for item in itens:
            areas.setdefault(item.get("area", "Geral"), []).append(item)
        for area in sorted(areas):
            st.markdown(f"**{area}**")
            for item in sorted(areas[area], key=lambda x: x.get("quando", ""), reverse=True):
                emoji = NIVEIS_AVISO.get(item.get("nivel"), "🔴")
                onde = f" · {item['hub']}" if item.get("hub") else ""
                vezes = f" (×{item['vezes']})" if item.get("vezes", 1) > 1 else ""
                st.caption(f"{emoji} {item.get('quando', '')}{onde} — {item.get('erro', '')}{vezes}")
                if item.get("dica"):
                    st.caption(f"↳ O que fazer: {item['dica']}")
        if st.button("Limpar avisos", key=f"limpar_avisos_persistencia_{hub or 'geral'}"):
            st.session_state["_erros_persistencia"] = []
            st.rerun()


def config_default():
    # Mantém "ats" e "db_link" por compatibilidade com versões antigas.
    return {
        "bash_list": "",
        "bash_v2": "",
        "ats": "",
        "ats_am": "",
        "ats_pm": "",
        "db_link": "",
        "auto_update_enabled": False,
        "auto_update_minutes": 60,
        "auto_next_at": "",
        "auto_last_attempt": "",
        "auto_last_status": "",
        "auto_last_error": "",
        "auto_last_duration": 0.0,
        "auto_last_type": "",
        "auto_history": [],
    }










def montar_dados_hub_para_salvar(hub):
    dados = dict(st.session_state.hubs.get(hub, {}))
    config = dict(st.session_state.config_por_hub.get(hub, config_default()))
    config["db_link"] = st.session_state.db_links_por_hub.get(hub, config.get("db_link", ""))
    dados["__config"] = config
    dados["__contatos"] = st.session_state.contatos_por_hub.get(hub, {})
    return dados


def aplicar_dados_hub_carregados(hub, dados):
    if not isinstance(dados, dict):
        return

    config = dados.get("__config", {})
    if isinstance(config, dict):
        atual = st.session_state.config_por_hub.get(hub, config_default())
        ats_legado = config.get("ats", atual.get("ats", ""))
        atual.update({
            "bash_list": config.get("bash_list", atual.get("bash_list", "")),
            "bash_v2": config.get("bash_v2", atual.get("bash_v2", "")),
            "ats": ats_legado,
            "ats_am": config.get("ats_am", atual.get("ats_am", ats_legado)),
            "ats_pm": config.get("ats_pm", atual.get("ats_pm", "")),
            "db_link": "",
            "auto_update_enabled": bool(config.get("auto_update_enabled", atual.get("auto_update_enabled", False))),
            "auto_update_minutes": int(config.get("auto_update_minutes", atual.get("auto_update_minutes", 60)) or 60),
            "auto_next_at": config.get("auto_next_at", atual.get("auto_next_at", "")),
            "auto_last_attempt": config.get("auto_last_attempt", atual.get("auto_last_attempt", "")),
            "auto_last_status": config.get("auto_last_status", atual.get("auto_last_status", "")),
            "auto_last_error": config.get("auto_last_error", atual.get("auto_last_error", "")),
            "auto_last_duration": float(config.get("auto_last_duration", atual.get("auto_last_duration", 0.0)) or 0.0),
            "auto_last_type": config.get("auto_last_type", atual.get("auto_last_type", "")),
            "auto_history": config.get("auto_history", atual.get("auto_history", [])) or [],
        })
        st.session_state.config_por_hub[hub] = atual
        st.session_state.db_links_por_hub[hub] = ""

    contatos = dados.get("__contatos", {})
    if isinstance(contatos, dict):
        st.session_state.contatos_por_hub[hub] = contatos

    metricas = {k: v for k, v in dados.items() if k not in ["__config", "__contatos"]}
    if metricas:
        st.session_state.hubs[hub].update(metricas)


def salvar_hub_supabase(hub):
    """Retorna True só se TUDO foi gravado. Erros ficam visíveis ao usuário."""
    if not supabase_configurado():
        safe_log("Supabase não configurado. Salvando apenas localmente.")
        return False
    try:
        sb = get_supabase()
        if not sb:
            return False

        atualizado_por = st.session_state.get("usuario_login", "")
        dados_hub = montar_dados_hub_para_salvar(hub)
        agora_iso = agora_brasil().isoformat()

        sb.table(SUPABASE_TABLE_HUBS).upsert({
            "hub": hub,
            "dados": dados_hub,
            "atualizado_por": atualizado_por,
            "atualizado_em": agora_iso,
        }, on_conflict="hub").execute()

        sb.table(SUPABASE_TABLE_ROTAS).upsert({
            "hub": hub,
            "rotas": st.session_state.rotas_por_hub.get(hub, []),
            "atualizado_por": atualizado_por,
            "atualizado_em": agora_iso,
        }, on_conflict="hub").execute()

        st.session_state[f"ultimo_salvamento_supabase_{hub}"] = agora_iso
        return True

    except Exception as e:
        registrar_erro_persistencia(f"Erro ao salvar {hub} no Supabase: {e}")
        return False


def salvar_todos_hubs_supabase():
    ok = True
    for hub in HUBS:
        ok = salvar_hub_supabase(hub) and ok
    return ok


def carregar_supabase():
    try:
        sb = get_supabase()
        if not sb:
            safe_log("Supabase não configurado. Carregando dados locais.")
            return False

        hubs_resp = sb.table(SUPABASE_TABLE_HUBS).select("*").execute()
        for item in hubs_resp.data or []:
            hub = item.get("hub")
            if hub in HUBS:
                aplicar_dados_hub_carregados(hub, item.get("dados", {}))

        rotas_resp = sb.table(SUPABASE_TABLE_ROTAS).select("*").execute()
        for item in rotas_resp.data or []:
            hub = item.get("hub")
            if hub in HUBS and isinstance(item.get("rotas"), list):
                st.session_state.rotas_por_hub[hub] = item["rotas"]

        return True

    except Exception as e:
        registrar_erro_persistencia(f"Erro ao carregar dados do Supabase: {e}")
        return False


def sincronizar_widgets_config_hub(hub):
    """Atualiza os campos da Configuração com o que veio do Supabase."""
    try:
        config = st.session_state.config_por_hub.get(hub, config_default())
        ats_legado = config.get("ats", "")
        st.session_state[f"bash_list_{hub}"] = config.get("bash_list", "")
        st.session_state[f"bash_v2_{hub}"] = config.get("bash_v2", "")
        st.session_state[f"ats_{hub}"] = ats_legado
        st.session_state[f"ats_am_{hub}"] = config.get("ats_am", ats_legado)
        st.session_state[f"ats_pm_{hub}"] = config.get("ats_pm", "")

        auto_ativa = bool(config.get("auto_update_enabled", False))
        auto_minutos = int(config.get("auto_update_minutes", 60) or 60)
        mapa_rotulos = {
            15: "15 minutos",
            30: "30 minutos",
            60: "1 hora",
            120: "2 horas",
        }

        st.session_state[f"auto_update_enabled_{hub}"] = auto_ativa
        st.session_state[f"auto_update_minutes_{hub}"] = auto_minutos
        st.session_state[f"auto_interval_label_{hub}"] = mapa_rotulos.get(auto_minutos, "1 hora")
    except Exception as e:
        registrar_aviso("Configuração", f"Não consegui preencher os campos da Configuração com os dados salvos: {e}", hub=hub, nivel="aviso")


def carregar_hub_supabase(hub, atualizar_widgets=False):
    """
    Carrega apenas um hub do Supabase.
    Isso evita usar cache antigo da sessão e impede sobrescrever alterações feitas por outro analista.
    """
    try:
        if hub not in HUBS:
            return False

        sb = get_supabase()
        if not sb:
            return False

        hubs_resp = (
            sb.table(SUPABASE_TABLE_HUBS)
            .select("*")
            .eq("hub", hub)
            .execute()
        )
        for item in hubs_resp.data or []:
            if isinstance(item.get("dados"), dict):
                aplicar_dados_hub_carregados(hub, item.get("dados", {}))

        rotas_resp = (
            sb.table(SUPABASE_TABLE_ROTAS)
            .select("*")
            .eq("hub", hub)
            .execute()
        )
        for item in rotas_resp.data or []:
            if isinstance(item.get("rotas"), list):
                st.session_state.rotas_por_hub[hub] = item["rotas"]

        if atualizar_widgets:
            sincronizar_widgets_config_hub(hub)

        st.session_state[f"ultimo_refresh_supabase_{hub}"] = agora_brasil().isoformat()
        return True

    except Exception as e:
        registrar_erro_persistencia(f"Erro ao carregar {hub} no Supabase: {e}")
        return False


def agora_brasil():
    return datetime.now(FUSO_BRASIL)


def html(txt):
    st.markdown(dedent(txt).strip(), unsafe_allow_html=True)


def img_base64(path):
    if path.exists():
        return base64.b64encode(path.read_bytes()).decode()
    return ""


@st.cache_data(show_spinner=False)
def _texto_css(mtime):
    return CSS_PATH.read_text(encoding="utf-8")


def aplicar_estilos():
    """Injeta o style.css (único lugar de estilos do app logado). Recarrega se o arquivo mudar."""
    try:
        if CSS_PATH.exists():
            st.markdown(f"<style>{_texto_css(CSS_PATH.stat().st_mtime)}</style>", unsafe_allow_html=True)
        else:
            registrar_aviso("Visual", "style.css não encontrado: o app aparece sem estilo.", nivel="aviso",
                            dica="Coloque o style.css na mesma pasta do app.py.")
    except Exception as e:
        registrar_aviso("Visual", f"Não consegui carregar o style.css: {e}", nivel="aviso")


logo64 = img_base64(LOGO_PATH)

# =========================================================
# LOGIN, USUÁRIOS E CONTROLE DE ACESSO
# =========================================================

_PBKDF2_ITERACOES = 240_000


def hash_senha(senha):
    """PBKDF2-SHA256 com salt aleatório (biblioteca padrão, sem dependências novas)."""
    salt = os.urandom(16)
    dk = hashlib.pbkdf2_hmac("sha256", str(senha or "").encode("utf-8"), salt, _PBKDF2_ITERACOES)
    return f"pbkdf2_sha256${_PBKDF2_ITERACOES}${salt.hex()}${dk.hex()}"


def _hash_senha_legado(senha):
    return hashlib.sha256(str(senha or "").encode("utf-8")).hexdigest()


def senha_confere(senha, armazenado):
    """Aceita o formato novo (PBKDF2) e o legado (SHA-256 puro) para migração transparente."""
    armazenado = str(armazenado or "")
    try:
        if armazenado.startswith("pbkdf2_sha256$"):
            _, iteracoes, salt, esperado = armazenado.split("$")
            dk = hashlib.pbkdf2_hmac("sha256", str(senha or "").encode("utf-8"), bytes.fromhex(salt), int(iteracoes))
            return hmac.compare_digest(dk.hex(), esperado)
        return hmac.compare_digest(_hash_senha_legado(senha), armazenado)
    except Exception:
        return False


def senha_precisa_upgrade(armazenado):
    return not str(armazenado or "").startswith("pbkdf2_sha256$")


def normalizar_login(login):
    return str(login or "").strip().lower()


def usuario_padrao_admin():
    """Admin inicial. A senha vem de st.secrets['ADMIN_INITIAL_PASSWORD'];
    sem ela, gera uma senha aleatória e imprime UMA vez no log do servidor."""
    try:
        senha = str(st.secrets.get("ADMIN_INITIAL_PASSWORD", "") or "")
    except Exception:
        senha = ""
    if not senha:
        senha = _secrets.token_urlsafe(12)
        print(f"[SEGURANCA] Senha temporária gerada para o admin 'nicolas': {senha} (troque em Gestão de usuários)", flush=True)
    return {
        "nicolas": {
            "nome": "Nicolas Queiroz",
            "email": "nicolas.queiroz@shopee.com",
            "senha_hash": hash_senha(senha),
            "perfil": "admin",
            "hub": "TODOS",
            "ativo": True,
        }
    }


def _carregar_json_local(path, padrao=None):
    try:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                dados = json.load(f)
                return dados if isinstance(dados, dict) else (padrao or {})
    except Exception as e:
        registrar_aviso("Arquivos locais", f"Não consegui ler {path.name}: {e}", nivel="aviso", dica="O arquivo pode estar corrompido; o app usa valores padrão.")
    return padrao or {}


def _salvar_json_local(path, dados, compacto=False):
    """Gravação atômica (arquivo temporário único + replace). Retorna True/False."""
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            if compacto:
                json.dump(dados, f, ensure_ascii=False, separators=(",", ":"))
            else:
                json.dump(dados, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception as e:
        registrar_erro_persistencia(f"Falha ao gravar {path.name}: {e}")
        try:
            tmp.unlink()
        except Exception:
            pass
        return False


def _supabase_ler_mapa(tabela, coluna_chave):
    """
    Lê registros do Supabase.
    Aceita dois formatos de tabela:
    1) usuario/token + dados(jsonb)
    2) colunas abertas: usuario, nome, email, senha_hash, perfil, hub, ativo...
    """
    sb = get_supabase()
    if not sb:
        return None
    try:
        resp = sb.table(tabela).select("*").execute()
        resultado = {}
        for item in resp.data or []:
            chave = item.get(coluna_chave)
            if not chave:
                continue

            if isinstance(item.get("dados"), dict):
                dados = item.get("dados", {})
            else:
                dados = {
                    k: v for k, v in item.items()
                    if k not in [coluna_chave, "id", "created_at", "updated_at", "atualizado_em"]
                }

            if isinstance(dados, dict):
                resultado[str(chave)] = dados
        return resultado
    except Exception as e:
        registrar_erro_persistencia(f"Erro ao carregar {tabela} do Supabase: {e}")
        return None


def _linha_supabase_generica(tabela, coluna_chave, chave, dados):
    """
    Monta uma linha compatível com dois modelos de tabela:
    - Modelo JSONB: chave + dados
    - Modelo aberto: usuario/nome/email/senha_hash/perfil/hub/ativo...
    A tentativa JSONB é feita primeiro; se a tabela não tiver a coluna dados,
    as funções abaixo fazem fallback automático para o modelo aberto.
    """
    dados = dados if isinstance(dados, dict) else {}
    return {
        coluna_chave: str(chave),
        "dados": dados,
        "atualizado_em": agora_brasil().isoformat()
    }


def _linha_supabase_aberta(tabela, coluna_chave, chave, dados):
    """Monta linha para tabelas Supabase com colunas abertas."""
    dados = dados if isinstance(dados, dict) else {}
    linha = {coluna_chave: str(chave)}

    if tabela == SUPABASE_TABLE_USUARIOS:
        linha.update({
            "nome": dados.get("nome", ""),
            "email": dados.get("email", ""),
            "senha_hash": dados.get("senha_hash", ""),
            "perfil": dados.get("perfil", "analista"),
            "hub": dados.get("hub", ""),
            "ativo": bool(dados.get("ativo", True)),
            "atualizado_em": agora_brasil().isoformat(),
        })
        return linha

    if tabela == SUPABASE_TABLE_PENDENTES:
        linha.update({
            "nome": dados.get("nome", ""),
            "email": dados.get("email", ""),
            "senha_hash": dados.get("senha_hash", ""),
            "perfil_solicitado": dados.get("perfil_solicitado", "analista"),
            "hub": dados.get("hub", ""),
            "status": dados.get("status", "pendente"),
            "criado_em": dados.get("criado_em", ""),
            "atualizado_em": agora_brasil().isoformat(),
        })
        return linha

    if tabela == SUPABASE_TABLE_SESSOES:
        linha.update({
            "usuario": dados.get("usuario", ""),
            "criado_em": dados.get("criado_em", ""),
            "atualizado_em": agora_brasil().isoformat(),
        })
        return linha

    linha.update(dados)
    linha["atualizado_em"] = agora_brasil().isoformat()
    return linha


def _supabase_salvar_mapa(tabela, coluna_chave, mapa):
    """
    Grava os registros do mapa por UPSERT. Não apaga mais a tabela inteira
    (antes, uma falha no meio do caminho ou duas pessoas salvando ao mesmo tempo
    podiam apagar todos os usuários). Remoções são feitas só por _supabase_remover_registro.
    """
    sb = get_supabase()
    if not sb:
        return False

    mapa = mapa if isinstance(mapa, dict) else {}
    linhas_json, linhas_abertas = [], []
    for chave, dados in mapa.items():
        if not chave or not isinstance(dados, dict):
            continue
        linhas_json.append(_linha_supabase_generica(tabela, coluna_chave, chave, dados))
        linhas_abertas.append(_linha_supabase_aberta(tabela, coluna_chave, chave, dados))

    if not linhas_json:
        return True

    try:
        sb.table(tabela).upsert(linhas_json, on_conflict=coluna_chave).execute()
        return True
    except Exception as e_json:
        safe_log(f"Fallback Supabase para {tabela} em colunas abertas: {e_json}")

    try:
        sb.table(tabela).upsert(linhas_abertas, on_conflict=coluna_chave).execute()
        return True
    except Exception as e_aberto:
        registrar_erro_persistencia(f"Erro ao salvar {tabela} no Supabase: {e_aberto}")
        return False


def _supabase_upsert_um_registro(tabela, coluna_chave, chave, dados, silencioso=False):
    """Salva um único registro sem apagar os demais. Aceita JSONB ou colunas abertas."""
    sb = get_supabase()
    if not sb:
        return False

    try:
        sb.table(tabela).upsert(
            _linha_supabase_generica(tabela, coluna_chave, chave, dados),
            on_conflict=coluna_chave
        ).execute()
        return True
    except Exception as e_json:
        safe_log(f"Fallback upsert Supabase para {tabela} em colunas abertas: {e_json}")

    try:
        sb.table(tabela).upsert(
            _linha_supabase_aberta(tabela, coluna_chave, chave, dados),
            on_conflict=coluna_chave
        ).execute()
        return True
    except Exception as e_aberto:
        if silencioso:
            safe_log(f"Erro ao salvar registro em {tabela}: {e_aberto}")
        else:
            registrar_erro_persistencia(f"Erro ao salvar registro em {tabela}: {e_aberto}")
        return False


def _supabase_ler_um(tabela, coluna_chave, chave):
    """Lê um único registro pela chave (sem baixar a tabela inteira)."""
    sb = get_supabase()
    if not sb or not chave:
        return None
    try:
        resp = sb.table(tabela).select("*").eq(coluna_chave, str(chave)).limit(1).execute()
        itens = resp.data or []
        if not itens:
            return None
        item = itens[0]
        if isinstance(item.get("dados"), dict):
            return item["dados"]
        return {k: v for k, v in item.items()
                if k not in [coluna_chave, "id", "created_at", "updated_at", "atualizado_em"]}
    except Exception as e:
        registrar_aviso("Login", f"Não consegui validar a sessão no Supabase ({tabela}): {e}", nivel="aviso", dica="Se o login cair sozinho, confira a tabela sessoes.")
        return None


def _supabase_remover_registro(tabela, coluna_chave, chave):
    sb = get_supabase()
    if not sb or not chave:
        return False
    try:
        sb.table(tabela).delete().eq(coluna_chave, str(chave)).execute()
        return True
    except Exception as e:
        registrar_erro_persistencia(f"Erro ao remover {chave} de {tabela}: {e}")
        return False


def salvar_usuario_individual(usuario, dados):
    """Cria/atualiza um usuário específico no Supabase e mantém backup local."""
    usuario = normalizar_login(usuario)
    if not usuario or not isinstance(dados, dict):
        return False

    ok_supabase = _supabase_upsert_um_registro(SUPABASE_TABLE_USUARIOS, "usuario", usuario, dados)

    usuarios_local = _carregar_json_local(USERS_PATH, {})
    if not isinstance(usuarios_local, dict):
        usuarios_local = {}
    usuarios_local[usuario] = dados
    _salvar_json_local(USERS_PATH, usuarios_local)

    return bool(ok_supabase)


def _corrigir_usuarios_legado(usuarios):
    usuarios = usuarios if isinstance(usuarios, dict) else {}
    alterou = False
    for _, dados in usuarios.items():
        if isinstance(dados, dict) and "senha" in dados and "senha_hash" not in dados:
            dados["senha_hash"] = hash_senha(dados.get("senha", ""))
            dados.pop("senha", None)
            alterou = True
    return usuarios, alterou


def carregar_usuarios():
    # Prioridade: Supabase. Fallback: arquivo local apenas se Supabase não estiver configurado/indisponível.
    try:
        usuarios_supabase = _supabase_ler_mapa(SUPABASE_TABLE_USUARIOS, "usuario")
        if usuarios_supabase is not None:
            usuarios_local = _carregar_json_local(USERS_PATH, {})
            if not isinstance(usuarios_local, dict):
                usuarios_local = {}

            # Se o Supabase ainda estiver vazio, usa o backup local antes de recriar apenas o admin.
            if not usuarios_supabase and usuarios_local:
                usuarios_supabase = usuarios_local
                salvar_usuarios(usuarios_supabase)

            if not usuarios_supabase:
                usuarios_supabase = usuario_padrao_admin()
                salvar_usuarios(usuarios_supabase)
                return usuarios_supabase

            usuarios_supabase, alterou = _corrigir_usuarios_legado(usuarios_supabase)
            if alterou:
                salvar_usuarios(usuarios_supabase)
            return usuarios_supabase
    except Exception as e:
        registrar_aviso("Login", f"Não consegui ler os usuários no Supabase; usando a cópia local: {e}", nivel="erro", dica="Confira a tabela usuarios e a chave do Supabase. Usuários novos podem não aparecer.")

    usuarios = _carregar_json_local(USERS_PATH, {})
    if not usuarios:
        usuarios = usuario_padrao_admin()
        salvar_usuarios(usuarios)
        return usuarios
    usuarios, alterou = _corrigir_usuarios_legado(usuarios)
    if alterou:
        salvar_usuarios(usuarios)
    return usuarios


def salvar_usuarios(usuarios):
    """Upsert de todos os usuários informados (sem apagar os demais)."""
    usuarios = usuarios if isinstance(usuarios, dict) else {}
    ok = _supabase_salvar_mapa(SUPABASE_TABLE_USUARIOS, "usuario", usuarios)
    local = _carregar_json_local(USERS_PATH, {})
    local.update(usuarios)
    _salvar_json_local(USERS_PATH, local)
    return ok


def carregar_pendentes():
    try:
        pendentes = _supabase_ler_mapa(SUPABASE_TABLE_PENDENTES, "usuario")
        if pendentes is not None:
            return pendentes
    except Exception as e:
        registrar_aviso("Login", f"Não consegui ler os cadastros pendentes no Supabase; usando a cópia local: {e}", nivel="aviso")
    return _carregar_json_local(PENDING_USERS_PATH, {})


def salvar_pendente_individual(usuario, dados):
    usuario = normalizar_login(usuario)
    if not usuario or not isinstance(dados, dict):
        return False
    local = _carregar_json_local(PENDING_USERS_PATH, {})
    local[usuario] = dados
    ok_local = _salvar_json_local(PENDING_USERS_PATH, local)
    if supabase_configurado():
        return _supabase_upsert_um_registro(SUPABASE_TABLE_PENDENTES, "usuario", usuario, dados)
    return ok_local


def remover_pendente(usuario):
    usuario = normalizar_login(usuario)
    ok = True
    if supabase_configurado():
        ok = _supabase_remover_registro(SUPABASE_TABLE_PENDENTES, "usuario", usuario)
    local = _carregar_json_local(PENDING_USERS_PATH, {})
    local.pop(usuario, None)
    _salvar_json_local(PENDING_USERS_PATH, local)
    return ok


SESSAO_DURACAO_HORAS = 12


def _sessao_expirada(sessao):
    try:
        exp = sessao.get("expira_iso")
        if exp:
            return datetime.fromisoformat(exp) < agora_brasil()
        criado = datetime.strptime(sessao.get("criado_em", ""), "%d/%m/%Y %H:%M").replace(tzinfo=FUSO_BRASIL)
        return criado + timedelta(hours=SESSAO_DURACAO_HORAS) < agora_brasil()
    except Exception:
        return True


def carregar_sessoes():
    """Cache local de sessões (a fonte compartilhada é o Supabase, quando disponível)."""
    sessoes = _carregar_json_local(SESSIONS_PATH, {})
    return {t: s for t, s in sessoes.items() if isinstance(s, dict) and not _sessao_expirada(s)}


def salvar_sessoes(sessoes):
    sessoes = sessoes if isinstance(sessoes, dict) else {}
    _salvar_json_local(SESSIONS_PATH, {t: s for t, s in sessoes.items() if not _sessao_expirada(s)})


def _sessao_gravar(token, dados):
    sessoes = carregar_sessoes()
    sessoes[token] = dados
    salvar_sessoes(sessoes)
    if supabase_configurado():
        _supabase_upsert_um_registro(SUPABASE_TABLE_SESSOES, "token", token, dados, silencioso=True)


def _sessao_obter(token):
    """Sessão válida (não expirada) ou None. Procura no cache local e depois no Supabase."""
    if not token:
        return None
    sessao = carregar_sessoes().get(token)
    if not sessao and supabase_configurado():
        sessao = _supabase_ler_um(SUPABASE_TABLE_SESSOES, "token", token)
    if not isinstance(sessao, dict) or _sessao_expirada(sessao) or not sessao.get("usuario"):
        return None
    return sessao


def _sessao_remover(token):
    if not token:
        return
    sessoes = carregar_sessoes()
    sessoes.pop(token, None)
    salvar_sessoes(sessoes)
    if supabase_configurado():
        _supabase_remover_registro(SUPABASE_TABLE_SESSOES, "token", token)


def encontrar_usuario_por_login(login_digitado, usuarios):
    login = normalizar_login(login_digitado)
    for usuario, dados in usuarios.items():
        if login == normalizar_login(usuario) or login == normalizar_login(dados.get("email", "")):
            return usuario, dados
    return None, None


def criar_sessao(usuario, dados):
    token = _secrets.token_urlsafe(32)
    usuario_norm = normalizar_login(usuario)
    agora = agora_brasil()

    _sessao_gravar(token, {
        "usuario": usuario_norm,
        "criado_em": agora.strftime("%d/%m/%Y %H:%M"),
        "expira_iso": (agora + timedelta(hours=SESSAO_DURACAO_HORAS)).isoformat(),
    })

    st.session_state.auth_token = token
    st.session_state.logado = True
    st.session_state.usuario_login = usuario_norm
    st.session_state.usuario_nome = dados.get("nome", usuario_norm)
    st.session_state.usuario_email = dados.get("email", "")
    st.session_state.perfil = dados.get("perfil", "analista")
    st.session_state.hub_permitido = dados.get("hub", "")

    st.query_params["auth"] = token
    st.query_params["u"] = usuario_norm
    return token


def restaurar_sessao_por_token():
    """
    Mantém o login ao navegar pelo app.
    SEGURANÇA: só restaura com um token válido e não expirado. O parâmetro ?u= da URL
    NÃO autentica mais ninguém (antes, ?u=nicolas entrava como admin sem senha).
    """
    if st.session_state.get("logado", False):
        token_atual = st.session_state.get("auth_token") or st.query_params.get("auth", "")
        usuario_atual = st.session_state.get("usuario_login") or ""
        if token_atual:
            st.query_params["auth"] = token_atual
        if usuario_atual:
            st.query_params["u"] = usuario_atual
        return True

    token = st.session_state.get("auth_token") or st.query_params.get("auth", "")
    sessao = _sessao_obter(token)
    if not sessao:
        return False

    usuario = normalizar_login(sessao.get("usuario", ""))
    dados = carregar_usuarios().get(usuario)
    if not dados or not dados.get("ativo", False):
        _sessao_remover(token)
        return False

    st.session_state.auth_token = token
    st.session_state.logado = True
    st.session_state.usuario_login = usuario
    st.session_state.usuario_nome = dados.get("nome", usuario)
    st.session_state.usuario_email = dados.get("email", "")
    st.session_state.perfil = dados.get("perfil", "analista")
    st.session_state.hub_permitido = dados.get("hub", "")

    st.query_params["auth"] = token
    st.query_params["u"] = usuario
    return True


def auth_query(extra=""):
    token = st.session_state.get("auth_token") or st.query_params.get("auth", "")
    usuario = st.session_state.get("usuario_login") or st.query_params.get("u", "")

    partes = []
    if token:
        partes.append(f"auth={token}")
    if usuario:
        partes.append(f"u={usuario}")
    if extra:
        partes.append(extra)
    return "&".join(partes)


def perfil_usuario():
    return str(st.session_state.get("perfil", "")).lower()


def usuario_logado_eh_gestao():
    return perfil_usuario() in ["admin", "lideranca", "liderança"]


def usuario_logado_eh_coordenador():
    return perfil_usuario() == "coordenador"


def usuario_pode_acessar_hub(hub):
    if usuario_logado_eh_gestao():
        return True
    hub_permitido = st.session_state.get("hub_permitido", "")
    return str(hub).upper() == str(hub_permitido).upper()


def hubs_visiveis_usuario():
    if usuario_logado_eh_gestao():
        return HUBS
    hub_permitido = st.session_state.get("hub_permitido", "")
    return [hub_permitido] if hub_permitido in HUBS else []


def usuario_pode_ver_consolidado():
    return usuario_logado_eh_gestao() or usuario_logado_eh_coordenador()


def fazer_logout():
    token = st.session_state.get("auth_token", st.query_params.get("auth", ""))
    if token:
        try:
            _sessao_remover(token)
        except Exception as e:
            registrar_aviso("Login", f"Não consegui encerrar a sessão no servidor: {e}", nivel="aviso")

    for chave in ["logado", "auth_token", "usuario_login", "usuario_nome", "usuario_email", "perfil", "hub_permitido"]:
        st.session_state.pop(chave, None)

    st.session_state.logado = False
    st.session_state.tela = "login"
    st.query_params.clear()
    st.query_params["tela"] = "login"
    st.rerun()


def render_login():
    import streamlit.components.v1 as components
    hora_atual = agora_brasil().strftime("%H:%M:%S")
    mostrar_cadastro = bool(st.session_state.get("mostrar_cadastro_login", False))

    html(f'''
<style>
[data-testid="stSidebar"], [data-testid="collapsedControl"], header, footer, #MainMenu {{display:none !important; visibility:hidden !important;}}
.stApp {{
    min-height:100vh !important;
    background:
        radial-gradient(circle at 38% 24%, rgba(255,90,0,.30) 0%, rgba(255,90,0,.10) 25%, transparent 48%),
        radial-gradient(circle at 92% 74%, rgba(238,77,45,.78) 0%, rgba(238,77,45,.42) 30%, transparent 60%),
        linear-gradient(112deg, #020815 0%, #06101f 38%, #160d15 60%, #ee4d2d 135%) !important;
    color:#fff !important; overflow-x:hidden !important;
}}
.block-container {{max-width:1950px !important; padding:22px 34px 16px 34px !important; margin:0 auto !important;}}
div[data-testid="column"] {{display:flex !important; align-items:center !important; justify-content:center !important;}}
div[data-testid="column"] > div {{width:100% !important;}}
div[data-testid="stForm"] {{
    border:2px solid rgba(255,102,42,.92) !important; border-radius:32px !important;
    background:linear-gradient(145deg, rgba(5,14,28,.96), rgba(7,7,16,.90)) !important;
    box-shadow:0 0 32px rgba(255,90,0,.38), inset 0 0 70px rgba(255,255,255,.035) !important;
    padding:70px 58px 54px 58px !important; min-height:900px !important; max-height:900px !important;
    max-width:720px !important; width:720px !important; margin:0 auto !important; overflow:hidden !important;
}}
.login-right-logo {{ text-align:center; margin-bottom:10px; }}
.login-right-logo img {{ width:235px; max-width:74%; }}
.login-right-sub {{ text-align:center; color:rgba(255,255,255,.92); font-size:16px; font-weight:800; margin-top:8px; }}
.login-right-accent {{ width:86px; height:4px; background:#ff5a21; border-radius:99px; margin:18px auto 30px auto; box-shadow:0 0 22px rgba(255,90,0,.80); }}
.login-access-divider {{ display:flex; align-items:center; gap:18px; color:rgba(255,255,255,.80); font-size:14px; font-weight:850; margin:24px 0 18px 0; }}
.login-access-divider::before, .login-access-divider::after {{ content:""; height:1px; flex:1; background:rgba(255,255,255,.22); }}
div[data-testid="stForm"] label {{ color:rgba(255,255,255,.90) !important; font-size:13px !important; font-weight:850 !important; }}
div[data-testid="stForm"] input {{ height:58px !important; background:rgba(4,13,27,.92) !important; border:1.5px solid rgba(255,90,0,.78) !important; color:#fff !important; border-radius:12px !important; font-size:14px !important; font-weight:700 !important; }}
div[data-testid="stFormSubmitButton"] button {{ width:100% !important; min-height:58px !important; border-radius:13px !important; border:1px solid rgba(255,90,0,.90) !important; font-size:16px !important; font-weight:950 !important; color:#fff !important; background:linear-gradient(90deg,#ff5a00,#f0442d) !important; }}
.login-note-bottom {{ margin-top:18px; text-align:center; color:rgba(255,255,255,.78); font-size:12px; line-height:1.40; font-weight:750; }}
.register-title {{ text-align:center; color:#ff5a21; font-size:22px; font-weight:1000; margin:8px 0 18px 0; }}
</style>
''')

    left, right = st.columns([1, 1], gap="large")
    left_html = f'''
<!doctype html><html><head><meta charset="utf-8"><style>
html, body {{ margin:0; padding:0; background:transparent; font-family:Arial, Helvetica, sans-serif; color:#fff; }}
.login-left-card {{ position:relative; height:900px; border-radius:32px; padding:46px 48px 36px 48px; border:1px solid rgba(255,255,255,.18); background: radial-gradient(circle at 70% 4%, rgba(255,90,0,.30), transparent 26%), linear-gradient(145deg, rgba(7,18,35,.97), rgba(8,9,20,.88)); box-shadow:0 34px 90px rgba(0,0,0,.40); overflow:hidden; box-sizing:border-box; }}
.login-left-content {{ position:relative; z-index:2; }}
.login-logo-white img {{ width:235px; filter:brightness(0) invert(1); margin-bottom:34px; }}
.login-chip {{ display:inline-flex; padding:9px 19px; border-radius:999px; border:1px solid rgba(255,105,55,.75); background:rgba(238,77,45,.14); color:#ffb09a; font-size:11px; font-weight:950; letter-spacing:1.8px; text-transform:uppercase; margin-bottom:22px; }}
.login-kicker {{ color:#fff; font-size:32px; font-weight:950; margin-bottom:12px; }}
.login-title-big {{ color:#ff5a21; font-size:54px; line-height:.96; font-weight:1000; margin:0 0 14px 0; }}
.login-subtitle-left {{ max-width:650px; color:rgba(245,247,255,.88); font-size:17px; line-height:1.34; font-weight:700; margin:0 0 24px 0; }}
.login-section-label {{ color:#ff6b2a; font-size:15px; font-weight:950; text-transform:uppercase; margin:0 0 12px 0; }}
.hubs-grid {{ display:grid; grid-template-columns:repeat(3, 1fr); gap:11px; margin-bottom:22px; }}
.hub-tile-login {{ min-height:98px; border-radius:14px; border:1px solid rgba(255,90,0,.78); background:rgba(7,16,31,.60); display:flex; flex-direction:column; align-items:center; justify-content:center; color:#fff; font-weight:950; font-size:17px; }}
.hub-tile-login span {{ font-size:32px; color:#ff5a21; margin-bottom:7px; line-height:1; }}
.monitor-grid-login {{ display:grid; grid-template-columns:repeat(5, 1fr); gap:10px; margin-bottom:18px; }}
.monitor-login-tile {{ min-height:94px; border-radius:14px; border:1px solid rgba(255,255,255,.20); background:rgba(13,23,42,.62); padding:13px 8px; text-align:center; box-sizing:border-box; }}
.monitor-login-tile .icon {{ font-size:24px; color:#ff5a21; margin-bottom:7px; }}
.monitor-login-tile b {{ display:block; font-size:14px; line-height:1.12; }}
.system-login-row {{ height:44px; border-radius:14px; border:1px solid rgba(255,255,255,.22); background:rgba(8,16,30,.52); display:flex; align-items:center; justify-content:space-between; padding:0 18px; margin:8px 0 18px 0; color:#fff; font-weight:800; font-size:14px; }}
.system-login-row .clock {{ color:#ff6b2a; font-size:16px; font-weight:950; }}
.login-footer-brand {{ display:grid; grid-template-columns:1.08fr 1px .9fr; align-items:center; gap:24px; padding-top:14px; border-top:1px solid rgba(255,255,255,.14); }}
.footer-title-login {{ font-size:19px; font-weight:950; color:#fff; }} .footer-sub-login {{ color:rgba(255,255,255,.82); font-size:13px; margin-top:2px; }} .footer-line-login {{ height:46px; background:rgba(255,255,255,.22); }} .footer-version-login {{ color:#ff5a21; font-size:14px; font-weight:950; }} .footer-author-login {{ color:#fff; font-size:13px; font-weight:850; margin-top:7px; }}
</style></head><body>
<div class="login-left-card"><div class="login-left-content">
<div class="login-logo-white"><img src="data:image/png;base64,{logo64}" /></div>
<div class="login-chip">⚡ Central logística inteligente</div><div class="login-kicker">Dashboard</div><h1 class="login-title-big">HUBS SPX</h1>
<p class="login-subtitle-left">Acompanhe em tempo real a performance dos hubs, rotas, drivers e indicadores operacionais.</p>
<div class="login-section-label">Nossos hubs</div><div class="hubs-grid">
<div class="hub-tile-login"><span>⌂</span>LPE-02</div><div class="hub-tile-login"><span>⌂</span>LPE-03</div><div class="hub-tile-login"><span>⌂</span>LPE-07</div><div class="hub-tile-login"><span>⌂</span>LPE-11</div><div class="hub-tile-login"><span>⌂</span>LPE-12</div><div class="hub-tile-login"><span>⌂</span>LPE-15</div></div>
<div class="login-section-label">Monitoramento em tempo real</div><div class="monitor-grid-login"><div class="monitor-login-tile"><div class="icon">⌖</div><b>Rotas<br>Ativas</b></div><div class="monitor-login-tile"><div class="icon">♙</div><b>Drivers<br>Conectados</b></div><div class="monitor-login-tile"><div class="icon">▥</div><b>Performance<br>Operacional</b></div><div class="monitor-login-tile"><div class="icon">◎</div><b>Delivery<br>Success</b></div><div class="monitor-login-tile"><div class="icon">◷</div><b>Atualizações<br>em Tempo Real</b></div></div>
<div class="system-login-row"><div>Sistema atualizado em tempo real</div><div class="clock">{hora_atual}</div></div>
<div class="login-footer-brand"><div><div class="footer-title-login">Shopee Express Brasil</div><div class="footer-sub-login">Operations Control Center</div></div><div class="footer-line-login"></div><div><div class="footer-version-login">Dashboard HUBS SPX</div><div class="footer-author-login">Criado por Nicolas Queiroz</div></div></div>
</div></div></body></html>
'''
    with left:
        components.html(left_html, height=920, scrolling=False)

    with right:
        if not mostrar_cadastro:
            with st.form("form_login_panel"):
                st.markdown(f'''<div class="login-right-logo"><img src="data:image/png;base64,{logo64}" /></div><div class="login-right-sub">Acesse com seu usuário ou e-mail corporativo</div><div class="login-right-accent"></div>''', unsafe_allow_html=True)
                login_digitado = st.text_input("Usuário ou e-mail", placeholder="Usuário ou usuario@shopee.com")
                senha_digitada = st.text_input("Senha", placeholder="Senha", type="password")
                st.checkbox("Lembrar-me", value=True)
                entrar = st.form_submit_button("ENTRAR NO PAINEL  →", use_container_width=True)
                st.markdown('<div class="login-access-divider">Não tem acesso?</div>', unsafe_allow_html=True)
                solicitar_tela = st.form_submit_button("♙  SOLICITAR CADASTRO DE USUÁRIO", use_container_width=True)
                st.markdown('<div class="login-note-bottom">Central segura SPX: o acesso é liberado conforme perfil operacional. Analistas visualizam apenas o hub cadastrado; liderança e admin visualizam a operação consolidada.</div>', unsafe_allow_html=True)

            if solicitar_tela:
                st.session_state["mostrar_cadastro_login"] = True
                st.rerun()
            if entrar:
                bloqueio_ate = st.session_state.get("_login_bloqueio_ate", 0)
                if time.time() < bloqueio_ate:
                    st.error(f"Muitas tentativas. Aguarde {int(bloqueio_ate - time.time())}s e tente novamente.")
                    st.stop()
                usuarios = carregar_usuarios()
                usuario, dados = encontrar_usuario_por_login(login_digitado, usuarios)
                if not dados:
                    st.error("Usuário/e-mail ou senha inválidos.")
                elif not dados.get("ativo", False):
                    st.error("Seu usuário está inativo. Procure a liderança/admin.")
                elif not senha_confere(senha_digitada, dados.get("senha_hash")):
                    tentativas = st.session_state.get("_login_tentativas", 0) + 1
                    st.session_state["_login_tentativas"] = tentativas
                    if tentativas >= 5:
                        st.session_state["_login_bloqueio_ate"] = time.time() + 60
                        st.session_state["_login_tentativas"] = 0
                    st.error("Usuário/e-mail ou senha inválidos.")
                else:
                    st.session_state["_login_tentativas"] = 0
                    if senha_precisa_upgrade(dados.get("senha_hash")):
                        dados["senha_hash"] = hash_senha(senha_digitada)
                        salvar_usuario_individual(usuario, dados)
                    token = criar_sessao(usuario, dados)
                    if not usuario_logado_eh_gestao() and st.session_state.hub_permitido in HUBS:
                        st.session_state.hub = st.session_state.hub_permitido
                        st.session_state.tela = "hub"
                        st.query_params.clear(); st.query_params["auth"] = token; st.query_params["u"] = st.session_state.usuario_login; st.query_params["tela"] = "hub"; st.query_params["hub"] = st.session_state.hub_permitido
                    else:
                        st.session_state.tela = "home"
                        st.query_params.clear(); st.query_params["auth"] = token; st.query_params["u"] = st.session_state.usuario_login; st.query_params["tela"] = "home"
                    st.rerun()
        else:
            with st.form("form_cadastro_panel"):
                st.markdown(f'''<div class="login-right-logo"><img src="data:image/png;base64,{logo64}" /></div><div class="register-title">Solicitar cadastro de usuário</div><div class="login-right-accent"></div>''', unsafe_allow_html=True)
                nome = st.text_input("Nome completo", placeholder="Nome completo")
                usuario = st.text_input("Usuário desejado", placeholder="usuario")
                email = st.text_input("E-mail", placeholder="usuario@shopee.com")
                hub = st.selectbox("Hub", HUBS)
                senha = st.text_input("Senha desejada", type="password", placeholder="Senha")
                confirmar = st.text_input("Confirmar senha", type="password", placeholder="Confirmar senha")
                solicitar = st.form_submit_button("SOLICITAR CADASTRO  →", use_container_width=True)
                voltar = st.form_submit_button("VOLTAR AO LOGIN", use_container_width=True)
            if voltar:
                st.session_state["mostrar_cadastro_login"] = False
                st.rerun()
            if solicitar:
                usuario_norm = normalizar_login(usuario)
                email_norm = normalizar_login(email)
                usuarios = carregar_usuarios()
                pendentes = carregar_pendentes()
                if not nome.strip() or not usuario_norm or not email_norm or not senha:
                    st.error("Preencha todos os campos.")
                elif senha != confirmar:
                    st.error("As senhas não conferem.")
                elif len(senha) < 8:
                    st.error("A senha deve ter pelo menos 8 caracteres.")
                elif usuario_norm in usuarios or usuario_norm in pendentes:
                    st.error("Esse usuário já existe ou já está pendente de aprovação.")
                elif any(email_norm == normalizar_login(d.get("email", "")) for d in usuarios.values()):
                    st.error("Esse e-mail já está cadastrado.")
                else:
                    pendentes[usuario_norm] = {"nome": nome.strip(), "email": email_norm, "senha_hash": hash_senha(senha), "perfil_solicitado": "analista", "hub": hub, "status": "pendente", "criado_em": agora_brasil().strftime("%d/%m/%Y %H:%M")}
                    if salvar_pendente_individual(usuario_norm, pendentes[usuario_norm]):
                        st.success("Cadastro solicitado com sucesso. Aguarde aprovação da liderança/admin.")
                    else:
                        st.error("Não foi possível registrar o cadastro agora. Tente novamente em instantes.")


def render_acesso_negado(hub):
    render_header("Acesso não permitido", "Você não possui permissão para visualizar este hub.")
    st.error(f"Acesso bloqueado para {hub}.")
    st.info(f"Hub liberado para seu usuário: {st.session_state.get('hub_permitido', '-')}")
    if st.button("Voltar", type="primary"):
        st.session_state.tela = "home"
        st.rerun()


def render_admin_usuarios():
    render_header("Gestão de usuários", "Aprove cadastros e controle o acesso por hub.")
    if not usuario_logado_eh_gestao():
        st.error("Acesso permitido apenas para liderança/admin.")
        return
    usuarios = carregar_usuarios()
    pendentes = carregar_pendentes()
    st.subheader("Cadastros pendentes")
    if not pendentes:
        st.info("Nenhum cadastro pendente.")
    else:
        for usuario, dados in list(pendentes.items()):
            with st.container(border=True):
                c1, c2, c3, c4 = st.columns([2.4, 1.2, 1.2, 1])
                with c1:
                    st.write(f"**{dados.get('nome', usuario)}**")
                    st.caption(f"Usuário: {usuario} | E-mail: {dados.get('email','')} | Solicitado em: {dados.get('criado_em','')}")
                with c2:
                    perfil_aprovado = st.selectbox("Perfil", ["analista", "coordenador", "lideranca", "admin"], key=f"perfil_pendente_{usuario}")
                with c3:
                    opcoes_hub = HUBS + ["TODOS"]
                    hub_atual = dados.get("hub", "LPE-12")
                    hub_aprovado = st.selectbox("Hub", opcoes_hub, index=opcoes_hub.index(hub_atual) if hub_atual in opcoes_hub else 0, key=f"hub_pendente_{usuario}")
                with c4:
                    if st.button("Aprovar", key=f"aprovar_{usuario}", type="primary", use_container_width=True):
                        usuarios[usuario] = {"nome": dados.get("nome", usuario), "email": dados.get("email", ""), "senha_hash": dados.get("senha_hash", ""), "perfil": perfil_aprovado, "hub": hub_aprovado, "ativo": True}
                        pendentes.pop(usuario, None)
                        salvar_usuario_individual(usuario, usuarios[usuario]); remover_pendente(usuario); st.rerun()
                    if st.button("Rejeitar", key=f"rejeitar_{usuario}", use_container_width=True):
                        pendentes.pop(usuario, None)
                        remover_pendente(usuario); st.rerun()

    st.subheader("Usuários cadastrados")
    for usuario, dados in list(usuarios.items()):
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([2.4, 1.2, 1.2, 1])
            with c1:
                st.write(f"**{dados.get('nome', usuario)}**")
                st.caption(f"Usuário: {usuario} | E-mail: {dados.get('email','')}")
            with c2:
                perfis = ["analista", "coordenador", "lideranca", "admin"]
                perfil_editado = st.selectbox("Perfil", perfis, index=perfis.index(dados.get("perfil", "analista")) if dados.get("perfil", "analista") in perfis else 0, key=f"perfil_user_{usuario}")
            with c3:
                hubs_opcoes = HUBS + ["TODOS"]
                hub_atual = dados.get("hub", "LPE-12")
                hub_editado = st.selectbox("Hub", hubs_opcoes, index=hubs_opcoes.index(hub_atual) if hub_atual in hubs_opcoes else 0, key=f"hub_user_{usuario}")
            with c4:
                ativo = st.toggle("Ativo", value=bool(dados.get("ativo", True)), key=f"ativo_user_{usuario}")
                if st.button("Salvar", key=f"salvar_user_{usuario}", type="primary", use_container_width=True):
                    dados["perfil"] = perfil_editado; dados["hub"] = hub_editado; dados["ativo"] = ativo
                    if salvar_usuario_individual(usuario, dados):
                        st.success("Usuário atualizado.")
                    else:
                        st.error("Não consegui salvar no Supabase. Veja os avisos de salvamento.")
            with st.expander("🔑 Redefinir senha"):
                nova_senha = st.text_input("Nova senha", type="password", key=f"nova_senha_{usuario}")
                if st.button("Redefinir senha", key=f"reset_senha_{usuario}"):
                    if len(nova_senha) < 8:
                        st.error("A senha deve ter pelo menos 8 caracteres.")
                    else:
                        dados["senha_hash"] = hash_senha(nova_senha)
                        if salvar_usuario_individual(usuario, dados):
                            st.success("Senha redefinida.")
                        else:
                            st.error("Não consegui salvar a nova senha no Supabase.")

    with st.expander("Criar usuário manualmente"):
        with st.form("form_criar_usuario_manual"):
            nome = st.text_input("Nome")
            usuario = st.text_input("Usuário")
            email = st.text_input("E-mail")
            senha = st.text_input("Senha", type="password")
            perfil = st.selectbox("Perfil", ["analista", "coordenador", "lideranca", "admin"], key="perfil_manual")
            hub = st.selectbox("Hub", HUBS + ["TODOS"], key="hub_manual")
            criar = st.form_submit_button("Criar usuário", use_container_width=True)
        if criar:
            usuario_norm = normalizar_login(usuario)
            email_norm = normalizar_login(email)

            if not nome.strip() or not usuario_norm or not email_norm or not senha:
                st.error("Preencha todos os campos.")
            elif usuario_norm in usuarios:
                st.error("Usuário já existe.")
            elif any(email_norm == normalizar_login(d.get("email", "")) for d in usuarios.values() if isinstance(d, dict)):
                st.error("Esse e-mail já está cadastrado.")
            else:
                novo_usuario = {
                    "nome": nome.strip(),
                    "email": email_norm,
                    "senha_hash": hash_senha(senha),
                    "perfil": perfil,
                    "hub": hub,
                    "ativo": True,
                }
                usuarios[usuario_norm] = novo_usuario
                if salvar_usuario_individual(usuario_norm, novo_usuario):
                    st.success("Usuário criado e salvo no Supabase.")
                    time.sleep(0.8)
                    st.rerun()
                else:
                    st.error("Não consegui salvar no Supabase. Confira SUPABASE_URL, SUPABASE_KEY e a tabela usuarios.")

# =========================================================
# ESTADO / CACHE
# =========================================================

def carregar_rotas_cache():
    dados = _carregar_json_local(ROTAS_CACHE_PATH, {})
    return dados if isinstance(dados, dict) else {}


def salvar_rotas_cache():
    return _salvar_json_local(ROTAS_CACHE_PATH, st.session_state.get("rotas_por_hub", {}), compacto=True)


def carregar_estado_persistido():
    estado = _carregar_json_local(STATE_PATH, {})
    rotas_cache = carregar_rotas_cache()
    if rotas_cache:
        estado["rotas_por_hub"] = rotas_cache
    return estado if isinstance(estado, dict) else {}


def salvar_estado_persistido(hub_para_salvar=None):
    """
    Salva cópia local (backup) e no Supabase (fonte oficial).
    Retorna True se o destino oficial gravou: Supabase quando configurado, senão o disco local.
    """
    try:
        estado = {
            "hub": st.session_state.get("hub", "LPE-12"),
            "tema_escuro": st.session_state.get("tema_escuro", False),
            "hubs": st.session_state.get("hubs", {}),
            "db_links_por_hub": st.session_state.get("db_links_por_hub", {}),
            "contatos_por_hub": st.session_state.get("contatos_por_hub", {}),
            "config_por_hub": st.session_state.get("config_por_hub", {}),
        }
        ok_local = _salvar_json_local(STATE_PATH, estado, compacto=True)
        ok_local = salvar_rotas_cache() and ok_local
    except Exception as e:
        ok_local = False
        registrar_erro_persistencia(f"Erro ao salvar estado local: {e}")

    if not supabase_configurado():
        return ok_local

    hub_alvo = hub_para_salvar or st.session_state.get("hub")
    if hub_alvo not in HUBS:
        return ok_local
    return salvar_hub_supabase(hub_alvo)

def hub_default():
    return {
        "Volume": 0, "Entregues": 0, "Pendentes": 0, "Pacotes em Rota de Entrega": 0,
        "Onhold": 0, "Total de Rotas": 0, "Não Coletadas": 0, "Última Atualização": "Sem atualização",
        "Volume AM": 0, "Entregues AM": 0, "Pendentes AM": 0, "Onhold AM": 0, "Rotas AM": 0, "Performance AM": 0,
        "Volume PM": 0, "Entregues PM": 0, "Pendentes PM": 0, "Onhold PM": 0, "Rotas PM": 0, "Performance PM": 0,
    }


if "hub" not in st.session_state:
    st.session_state.hub = "LPE-12"
if "tela" not in st.session_state:
    st.session_state.tela = "home"
if "tema_escuro" not in st.session_state:
    st.session_state.tema_escuro = False
if "hubs" not in st.session_state:
    st.session_state.hubs = {hub: hub_default() for hub in HUBS}
if "rotas_por_hub" not in st.session_state:
    st.session_state.rotas_por_hub = {hub: [] for hub in HUBS}
if "terminal" not in st.session_state:
    st.session_state.terminal = []
if "config_por_hub" not in st.session_state:
    st.session_state.config_por_hub = {hub: config_default() for hub in HUBS}
if "db_links_por_hub" not in st.session_state:
    st.session_state.db_links_por_hub = {hub: "" for hub in HUBS}
if "contatos_por_hub" not in st.session_state:
    st.session_state.contatos_por_hub = {hub: {} for hub in HUBS}
# Inicializa hubs novos em sessões já abertas, preservando os dados existentes.
for _hub in HUBS:
    st.session_state.hubs.setdefault(_hub, hub_default())
    st.session_state.rotas_por_hub.setdefault(_hub, [])
    st.session_state.config_por_hub.setdefault(_hub, config_default())
    st.session_state.db_links_por_hub.setdefault(_hub, "")
    st.session_state.contatos_por_hub.setdefault(_hub, {})

if "consolidado_resultado" not in st.session_state:
    st.session_state.consolidado_resultado = None

if "estado_carregado" not in st.session_state:
    # O Supabase é a fonte oficial. O arquivo local é compartilhado por TODOS os usuários
    # do servidor, então só é usado como reserva quando o Supabase não está disponível
    # (antes ele era lido sempre e podia mostrar dados de outro analista/hub).
    _supabase_ok = carregar_supabase() if supabase_configurado() else False
    if not _supabase_ok:
        if supabase_configurado():
            registrar_erro_persistencia("Não foi possível ler o Supabase: exibindo a última cópia local, que pode estar desatualizada.")
        estado = carregar_estado_persistido()
        if estado:
            st.session_state.hub = estado.get("hub", st.session_state.hub)
            st.session_state.tema_escuro = estado.get("tema_escuro", st.session_state.tema_escuro)

            hubs_salvos = estado.get("hubs", {})
            if isinstance(hubs_salvos, dict):
                for h in HUBS:
                    if h in hubs_salvos and isinstance(hubs_salvos[h], dict):
                        st.session_state.hubs[h].update(hubs_salvos[h])

            rotas_salvas = estado.get("rotas_por_hub", {})
            if isinstance(rotas_salvas, dict):
                for h in HUBS:
                    if h in rotas_salvas and isinstance(rotas_salvas[h], list):
                        st.session_state.rotas_por_hub[h] = rotas_salvas[h]

            config_salva = estado.get("config_por_hub", {})
            if isinstance(config_salva, dict):
                for h in HUBS:
                    if isinstance(config_salva.get(h), dict):
                        atual = st.session_state.config_por_hub.get(h, config_default())
                        atual.update(config_salva[h])
                        st.session_state.config_por_hub[h] = atual

            db_links = estado.get("db_links_por_hub", {})
            if isinstance(db_links, dict):
                st.session_state.db_links_por_hub.update(db_links)
                for h in HUBS:
                    if st.session_state.db_links_por_hub.get(h):
                        st.session_state.config_por_hub[h]["db_link"] = st.session_state.db_links_por_hub[h]

            contatos = estado.get("contatos_por_hub", {})
            if isinstance(contatos, dict):
                st.session_state.contatos_por_hub.update(contatos)

    st.session_state.estado_carregado = True

params = st.query_params
if "tela" in params:
    st.session_state.tela = params.get("tela", "home")
if "hub" in params:
    hub_param = params.get("hub")
    if hub_param in HUBS:
        st.session_state.hub = hub_param
        if params.get("tela", "hub") == "hub":
            st.session_state.tela = "hub"
if "theme" in params:
    st.session_state.tema_escuro = params.get("theme", "light") == "dark"
if "logado" not in st.session_state:
    st.session_state.logado = False

restaurar_sessao_por_token()
if st.session_state.get("tela") == "logout":
    fazer_logout()
if not st.session_state.get("logado", False):
    render_login()
    st.stop()

# =========================================================
# FUNÇÕES DE DADOS / API
# =========================================================

def log(msg):
    st.session_state.terminal.append(f"> {msg}")


def limpar_ats(texto):
    return [at.strip().upper() for at in texto.replace(",", "\n").replace(";", "\n").splitlines() if at.strip()]


def normalizar_nome(nome):
    texto = str(nome or "").strip().lower()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(ch for ch in texto if unicodedata.category(ch) != "Mn")
    texto = re.sub(r"[^a-z0-9 ]+", " ", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto


def limpar_telefone(valor):
    numero = re.sub(r"\D+", "", str(valor or ""))
    if not numero:
        return ""
    if numero.startswith("00"):
        numero = numero[2:]
    if len(numero) in (10, 11):
        numero = "55" + numero
    return numero


def converter_link_google_csv(link):
    link = str(link or "").strip()
    if not link:
        return ""
    if "docs.google.com/spreadsheets" not in link:
        return link
    gid = "0"
    gid_match = re.search(r"[#&?]gid=(\d+)", link)
    if gid_match:
        gid = gid_match.group(1)
    if "/d/e/" in link:
        base = link.split("?")[0]
        if base.endswith("/pubhtml"):
            base = base.replace("/pubhtml", "/pub")
        elif not base.endswith("/pub"):
            base = base.rstrip("/") + "/pub"
        return f"{base}?output=csv&gid={gid}"
    id_match = re.search(r"/spreadsheets/d/([a-zA-Z0-9-_]+)", link)
    if id_match:
        return f"https://docs.google.com/spreadsheets/d/{id_match.group(1)}/export?format=csv&gid={gid}"
    return link


def carregar_database_contatos(link_database):
    url = converter_link_google_csv(link_database)
    if not url:
        return {}
    resp = requests.get(url, timeout=45)
    resp.raise_for_status()
    conteudo = resp.content.decode("utf-8-sig", errors="replace")
    leitor = csv.reader(StringIO(conteudo))
    contatos = {}
    for linha in leitor:
        if len(linha) < 9:
            continue
        nome = str(linha[1] or "").strip()
        telefone = limpar_telefone(linha[8] if len(linha) > 8 else "")
        if not nome or not telefone:
            continue
        nome_norm = normalizar_nome(nome)
        if nome_norm and nome_norm not in contatos:
            contatos[nome_norm] = telefone
    return contatos


def carregar_database_arquivo(arquivo):
    """Carrega contatos da Database.

    Prioriza cabeçalhos Driver Name / Phone Number (base SPX atual) e mantém
    compatibilidade com o formato legado (nome na coluna B e telefone na I).
    """
    if arquivo is None:
        return {}
    nome_arquivo = arquivo.name.lower()
    contatos = {}

    def adicionar_contato(nome, telefone):
        nome = str(nome or "").strip()
        telefone = limpar_telefone(telefone)
        if not nome or not telefone:
            return
        nome_norm = normalizar_nome(nome)
        if nome_norm and nome_norm not in contatos:
            contatos[nome_norm] = telefone

    def processar_linhas(linhas):
        linhas = list(linhas)
        if not linhas:
            return
        cab = [normalizar_nome(v) for v in linhas[0]]
        mapa = {v: i for i, v in enumerate(cab) if v}
        idx_nome = mapa.get("driver name")
        idx_tel = mapa.get("phone number")
        inicio = 1 if idx_nome is not None and idx_tel is not None else 0
        # Compatibilidade com Database antiga do dashboard: B = nome / I = telefone.
        if idx_nome is None:
            idx_nome = 1
        if idx_tel is None:
            idx_tel = 8
        for linha in linhas[inicio:]:
            linha = list(linha)
            if len(linha) <= max(idx_nome, idx_tel):
                continue
            adicionar_contato(linha[idx_nome], linha[idx_tel])

    if nome_arquivo.endswith((".csv", ".txt")):
        conteudo = arquivo.getvalue().decode("utf-8-sig", errors="replace")
        processar_linhas(csv.reader(StringIO(conteudo)))
        return contatos
    if nome_arquivo.endswith((".xlsx", ".xlsm")):
        if openpyxl is None:
            raise ValueError("Para ler XLSX, instale openpyxl: pip install openpyxl")
        wb = openpyxl.load_workbook(BytesIO(arquivo.getvalue()), data_only=True, read_only=True)
        ws = wb.active
        processar_linhas(ws.iter_rows(values_only=True))
        return contatos
    if nome_arquivo.endswith(".xls"):
        if pd is None:
            raise ValueError("Para ler XLS, instale pandas e xlrd: pip install pandas xlrd")
        df = pd.read_excel(BytesIO(arquivo.getvalue()), header=None)
        processar_linhas(df.fillna("").values.tolist())
        return contatos
    raise ValueError("Formato não suportado. Envie .xlsx, .xls ou .csv")

def buscar_contato_motorista(nome_motorista, contatos):
    nome_norm = normalizar_nome(nome_motorista)
    if not nome_norm or not contatos:
        return ""
    if nome_norm in contatos:
        return contatos[nome_norm]
    partes = set(nome_norm.split())
    melhor_telefone = ""
    melhor_score = 0
    for nome_base, telefone in contatos.items():
        partes_base = set(nome_base.split())
        if not partes or not partes_base:
            continue
        score = len(partes & partes_base) / max(len(partes), len(partes_base))
        if score > melhor_score:
            melhor_score = score
            melhor_telefone = telefone
    return melhor_telefone if melhor_score >= 0.65 else ""


def montar_link_whatsapp(hub, rota):
    telefone = limpar_telefone(rota.get("Telefone", ""))
    motorista = str(rota.get("Motorista", "") or "").strip()
    if not telefone or motorista.upper() == "NÃO BIPADA" or not motorista:
        return ""
    texto = f"""Segue performance do horário!

📊 HUB {hub}
Motorista: {motorista}
AT: {rota.get('AT', '')}
Total: {rota.get('Total', 0)}
Entregues: {rota.get('Entregues', 0)}
Pendentes: {rota.get('Pendentes', 0)}
On Hold: {rota.get('On Hold', 0)}
Performance: {rota.get('Performance %', '0.0%')}
Hora bipada: {rota.get('Hora Bipada', 'Falta bipar')}
Bairro: {rota.get('Bairro', '')}
Cluster: {rota.get('Cluster', '')}

Sua rota ainda possui pacotes pendentes. Precisamos que avance com prioridade.
"""
    return "https://api.whatsapp.com/send?phone=" + telefone + "&text=" + quote(texto)


def aplicar_contatos_nas_rotas(rotas, contatos):
    for rota in rotas:
        rota["Telefone"] = buscar_contato_motorista(rota.get("Motorista", ""), contatos)
    return rotas


def epoch_para_data(valor):
    try:
        valor = int(valor)
        if valor <= 0:
            return "Falta bipar"
            
        return ( 
            datetime.fromtimestamp(valor, tz=ZoneInfo("UTC"))
        .astimezone(FUSO_BRASIL) 
        .strftime("%d/%m/%Y %H:%M:%S")
        )
        
    except Exception:
        return "Falta bipar"


def obter_hora_bipada(rota):
    try:
        assigned_order_count = int(rota.get("assigned_order_count") or 0)
    except Exception:
        assigned_order_count = 0
    try:
        status = int(rota.get("status") or 0)
    except Exception:
        status = 0
    try:
        route_call_up_status = int(rota.get("route_call_up_status") or 0)
    except Exception:
        route_call_up_status = 0
    assigned_time = rota.get("assigned_time")
    if assigned_order_count <= 0 or status == 1 or route_call_up_status == 5 or assigned_time in [None, "", 0, "0"]:
        return "Falta bipar"
    return epoch_para_data(assigned_time)


def parse_hora_bipada_texto(valor):
    texto = str(valor or "").strip()
    if not texto or texto.lower() in ["falta bipar", "não bipada", "nao bipada", "-"]:
        return None
    try:
        return datetime.strptime(texto, "%d/%m/%Y %H:%M:%S")
    except Exception:
        return None


def calcular_percentual_progresso(rota):
    try:
        total = int(rota.get("Total") or 0)
        entregues = int(rota.get("Entregues") or 0)
        if total > 0:
            return min(max((entregues / total) * 100, 0), 100)
    except Exception:
        pass
    try:
        performance = rota.get("Performance", 0)
        if isinstance(performance, str):
            performance = performance.replace("%", "").replace(",", ".").strip()
            valor = float(performance)
            return min(max(valor, 0), 100)
        return min(max(float(performance) * 100, 0), 100)
    except Exception:
        return 0


def calcular_taxa_esperada_entrega(rota, horas_meta=8):
    hora_bipada = parse_hora_bipada_texto(rota.get("Hora Bipada", ""))
    if hora_bipada is None:
        return None
    try:
        hora_bipada = hora_bipada.replace(tzinfo=FUSO_BRASIL)
        horas_passadas = (agora_brasil() - hora_bipada).total_seconds() / 3600
        horas_passadas = max(horas_passadas, 0)
        return min((horas_passadas / horas_meta) * 100, 100)
    except Exception:
        return None



LIMITE_SEM_BAIXA_ALERTA_MIN = 30
LIMITE_SEM_BAIXA_CRITICO_MIN = 60


def formatar_hora_curta(texto):
    """'30/12/2026 08:02:11' -> '08:02' (hoje) ou '29/12 08:02' (outro dia). Texto inválido volta como veio."""
    try:
        dt = datetime.strptime(str(texto).strip(), "%d/%m/%Y %H:%M:%S")
    except Exception:
        return str(texto)
    if dt.date() == agora_brasil().date():
        return dt.strftime("%H:%M")
    return dt.strftime("%d/%m %H:%M")


def formatar_duracao_curta(minutos):
    minutos = int(max(minutos, 0))
    if minutos < 60:
        return f"{minutos} min"
    return f"{minutos // 60}h {minutos % 60:02d}min"


def formatar_duracao_compacta(minutos):
    """Para células estreitas: 23 -> '23m'; 76 -> '1h16'."""
    minutos = int(max(minutos, 0))
    return f"{minutos}m" if minutos < 60 else f"{minutos // 60}h{minutos % 60:02d}"


def calcular_indicadores_rota(rota, agora=None):
    """Indicadores da rota para o detalhe: status, tempo sem baixa, ritmo e previsão de término.
    Tudo que depende de dado ausente volta None (a tela mostra '-' em vez de inventar valor)."""
    agora = agora or agora_brasil()

    def _int(chave):
        try:
            return int(rota.get(chave) or 0)
        except Exception:
            return 0

    total, entregues = _int("Total"), _int("Entregues")
    pendentes, onhold = _int("Pendentes"), _int("On Hold")
    primeira, ultima = _int("Primeira Baixa"), _int("Última Baixa")
    concluida = bool(rota.get("Rota Concluida V2", False)) or (total > 0 and pendentes == 0 and onhold == 0 and entregues >= total)

    bipada = parse_hora_bipada_texto(rota.get("Hora Bipada", ""))
    bipada = bipada.replace(tzinfo=FUSO_BRASIL) if bipada else None

    if bipada is None:
        status = "Aguardando bipar"
    elif concluida:
        status = "Concluída"
    else:
        status = "Em rota"

    min_sem_baixa = None
    if ultima and status == "Em rota":
        min_sem_baixa = max((agora - _hora_brasil_de_epoch(ultima)).total_seconds() / 60, 0)

    ritmo_hora = previsao = None
    if bipada and status == "Em rota" and entregues > 0:
        horas = (agora - bipada).total_seconds() / 3600
        if horas >= 0.25:
            ritmo_hora = entregues / horas
            if pendentes > 0 and ritmo_hora > 0:
                previsao = agora + timedelta(hours=pendentes / ritmo_hora)

    if min_sem_baixa is not None and pendentes > 0 and min_sem_baixa >= LIMITE_SEM_BAIXA_CRITICO_MIN:
        alerta = "critico"
    elif min_sem_baixa is not None and pendentes > 0 and min_sem_baixa >= LIMITE_SEM_BAIXA_ALERTA_MIN:
        alerta = "atencao"
    else:
        alerta = None

    return {
        "status": status, "concluida": concluida, "bipada": bipada,
        "primeira_baixa": _hora_brasil_de_epoch(primeira) if primeira else None,
        "ultima_baixa": _hora_brasil_de_epoch(ultima) if ultima else None,
        "min_sem_baixa": min_sem_baixa, "ritmo_hora": ritmo_hora, "previsao": previsao, "alerta": alerta,
        "pendentes": pendentes, "onhold": onhold, "entregues": entregues, "total": total,
    }


def render_barra_percentual(percentual, texto_extra=""):
    try:
        percentual = float(percentual)
    except Exception:
        percentual = 0
    percentual = min(max(percentual, 0), 100)
    return f'''<div class="route-progress"><div class="route-progress-top"><b>{percentual:.1f}%</b><span>{str(texto_extra or '')}</span></div><div class="route-progress-bg"><div class="route-progress-fill" style="width:{percentual:.1f}%;"></div></div></div>'''


def _esperada(rota):
    taxa = calcular_taxa_esperada_entrega(rota)
    return "-" if taxa is None else f"{taxa:.1f}%"

_thread_local_http = threading.local()

def get_http_session():
    session = getattr(_thread_local_http, "session", None)
    if session is None:
        session = requests.Session()
        _thread_local_http.session = session
    return session


def parse_curl(curl_text):
    """
    Interpreta cURL copiado do Chrome/Edge em diferentes formatos:
    - aspas simples ou duplas;
    - URL sem aspas;
    - comando em uma ou várias linhas;
    - quebra de linha do Windows;
    - opção --url;
    - cookie em -b/--cookie;
    - corpo em --data-raw/--data/--data-binary.
    """
    texto = str(curl_text or "").strip()
    texto = texto.replace("\r\n", "\n").replace("\r", "\n")
    texto = texto.replace("\\\n", " ")
    texto = re.sub(r"`\s*\n", " ", texto)  # PowerShell
    texto = re.sub(r"\^\s*\n", " ", texto)  # CMD
    texto = re.sub(r"\s+", " ", texto).strip()

    url = ""
    headers = {}
    cookies = ""
    data_raw = None

    padroes_url = [
        r"\bcurl(?:\.exe)?\s+(?:--location\s+)?'([^']+)'",
        r'\bcurl(?:\.exe)?\s+(?:--location\s+)?"([^"]+)"',
        r"\bcurl(?:\.exe)?\s+(?:--location\s+)?(https?://[^\s'\"\\]+)",
        r"--url\s+'([^']+)'",
        r'--url\s+"([^"]+)"',
        r"--url\s+(https?://[^\s'\"\\]+)",
    ]
    for padrao in padroes_url:
        achou = re.search(padrao, texto, flags=re.IGNORECASE)
        if achou:
            url = achou.group(1).strip()
            break

    # Também aceita quando o usuário cola somente a URL.
    if not url and re.fullmatch(r"https?://\S+", texto):
        url = texto.strip()

    padroes_header = [
        r"(?:-H|--header)\s+\$?'([^']+)'",
        r'(?:-H|--header)\s+"([^"]+)"',
    ]
    for padrao in padroes_header:
        for achou in re.finditer(padrao, texto, flags=re.IGNORECASE):
            header = achou.group(1)
            if ":" in header:
                chave, valor = header.split(":", 1)
                headers[chave.strip()] = valor.strip()

    padroes_cookie = [
        r"(?:-b|--cookie)\s+'([^']+)'",
        r'(?:-b|--cookie)\s+"([^"]+)"',
    ]
    for padrao in padroes_cookie:
        achou = re.search(padrao, texto, flags=re.IGNORECASE)
        if achou:
            cookies = achou.group(1).strip()
            break

    padroes_dados = [
        r"(?:--data-raw|--data-binary|--data)\s+'([^']*)'",
        r'(?:--data-raw|--data-binary|--data)\s+"((?:\\.|[^"])*)"',
    ]
    for padrao in padroes_dados:
        achou = re.search(padrao, texto, flags=re.IGNORECASE)
        if achou:
            data_raw = achou.group(1).strip()
            break

    if cookies:
        headers["cookie"] = cookies

    headers_lower = {k.lower(): v for k, v in headers.items()}
    if "content-type" not in headers_lower and "assignment_task/search/v2" in url:
        headers["content-type"] = "application/json;charset=UTF-8"

    return url, headers, data_raw


def base_url_do_curl(curl_text):
    url, _, _ = parse_curl(curl_text)
    if not url:
        raise ValueError("Não consegui identificar a URL no bash.")
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def executar_curl(curl_text, body_override=None):
    url, headers, data_raw = parse_curl(curl_text)
    if not url:
        raise ValueError("URL não encontrada no bash/cURL.")
    if not data_raw and "assignment_task/search/v2" in url:
        data_raw = '{"pageno":1,"count":100,"search_type":0}'
    method = "POST" if data_raw else "GET"
    if body_override is not None:
        method = "POST"
        data_raw = json.dumps(body_override, ensure_ascii=False)
    session = get_http_session()
    if method == "POST":
        resp = session.post(url, headers=headers, data=data_raw, timeout=25)
    else:
        resp = session.get(url, headers=headers, timeout=25)
    resp.raise_for_status()
    return resp.json()


def carregar_json_ou_curl(texto):
    texto = str(texto or "").strip()
    if not texto:
        return None
    if texto.startswith("{"):
        return json.loads(texto)
    return executar_curl(texto)


def extrair_lista_v2(resposta):
    if not isinstance(resposta, dict):
        return []
    data = resposta.get("data", resposta)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for chave in ["list", "rows", "items", "route_list", "task_list", "assignment_task_list", "assignment_tasks", "records"]:
            if isinstance(data.get(chave), list):
                return data.get(chave)
        result = data.get("result")
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            for chave in ["list", "rows", "items", "route_list", "task_list", "assignment_task_list", "records"]:
                if isinstance(result.get(chave), list):
                    return result.get(chave)
    return []


def buscar_todas_paginas_v2(curl_v2, limite_paginas=50, count=100):
    texto_v2 = str(curl_v2 or "").strip()
    if not texto_v2:
        raise ValueError("Bash V2 não configurado.")

    # Quando foi colado o JSON de resposta em vez do cURL, usa a lista disponível.
    if texto_v2.startswith("{"):
        try:
            resposta_json = json.loads(texto_v2)
        except Exception as e:
            raise ValueError(f"JSON do V2 inválido: {e}")

        lista_json = extrair_lista_v2(resposta_json)
        if not lista_json:
            raise ValueError(
                "O conteúdo do V2 é um JSON, mas não contém rotas em data.list. "
                "Cole o cURL do V2 para buscar todas as páginas."
            )
        log(f"V2 carregado pelo JSON informado: {len(lista_json)} rotas")
        return lista_json

    todas = []
    url, headers, data_raw = parse_curl(texto_v2)
    if not url:
        raise ValueError(
            "URL do V2 não encontrada. Recarregue as configurações salvas ou cole novamente "
            "o cURL completo da consulta V2."
        )

    if data_raw:
        try:
            body_base = json.loads(data_raw)
        except Exception:
            body_base = {"pageno": 1, "count": count, "search_type": 0}
    else:
        body_base = {"pageno": 1, "count": count, "search_type": 0}

    progresso_v2 = st.progress(0)
    status_v2 = st.empty()
    status_v2.info("Consultando V2... iniciando busca de todas as páginas")
    total_api = None
    paginas_estimadas = limite_paginas

    try:
        for pagina in range(1, limite_paginas + 1):
            status_v2.info(f"Consultando V2... página {pagina}/{paginas_estimadas}")
            progresso_v2.progress(min(pagina / max(paginas_estimadas, 1), 0.98))

            body = dict(body_base)
            body["pageno"] = pagina
            body["count"] = count

            resposta = executar_curl(texto_v2, body_override=body)
            data = resposta.get("data", {}) if isinstance(resposta, dict) else {}
            lista = extrair_lista_v2(resposta)

            if total_api is None and isinstance(data, dict):
                total_api = (
                    data.get("total")
                    or data.get("total_count")
                    or data.get("totalCount")
                    or 0
                )
                try:
                    total_api = int(total_api or 0)
                except Exception:
                    total_api = 0

                if total_api:
                    paginas_estimadas = min(
                        limite_paginas,
                        max(math.ceil(total_api / count), 1)
                    )

            if not lista:
                if pagina == 1:
                    try:
                        status_v2.info("V2 retornou vazio. Tentando consulta original...")
                        resposta_original = executar_curl(texto_v2)
                        lista_original = extrair_lista_v2(resposta_original)
                        if lista_original:
                            todas.extend(lista_original)
                    except Exception:
                        pass
                break

            todas.extend(lista)
            status_v2.info(f"Consultando V2... {len(todas)} rotas recebidas")

            if total_api and len(todas) >= total_api:
                break
            if not total_api and len(lista) < count:
                break
    finally:
        progresso_v2.progress(1.0)
        time.sleep(0.10)
        progresso_v2.empty()
        status_v2.empty()

    log(f"V2 carregado: {len(todas)} rotas")
    return todas


def extrair_lista_pacotes(resposta):
    if not isinstance(resposta, dict):
        return []
    data = resposta.get("data", resposta)
    if isinstance(data, dict):
        for chave in ["list", "orders", "order_list", "package_list", "tracking_list"]:
            if isinstance(data.get(chave), list):
                return data.get(chave)
    if isinstance(data, list):
        return data
    return []


def normalizar_status_pacote(valor):
    """Normaliza status numérico/texto da API para comparação segura."""
    texto = str(valor or "").strip().lower()
    texto = unicodedata.normalize("NFD", texto)
    texto = "".join(ch for ch in texto if unicodedata.category(ch) != "Mn")
    texto = texto.replace(" ", "_").replace("-", "_")
    texto = re.sub(r"[^a-z0-9_]+", "", texto)
    texto = re.sub(r"_+", "_", texto).strip("_")
    return texto


def extrair_status_pacote(pacote):
    """
    Retorna todos os status encontrados no pacote.

    Importante: algumas respostas trazem o código numérico em `status` e o nome
    operacional em outro campo, como `status_name`, `status_desc` ou similar.
    Por isso não podemos parar no primeiro campo numérico, senão status como
    SP_Ready_Collection ficam fora do cálculo.
    """
    if not isinstance(pacote, dict):
        return []

    chaves_status = [
        "status", "status_name", "status_text", "status_desc", "status_description",
        "tracking_status", "tracking_status_name", "tracking_status_text",
        "order_status", "order_status_name", "order_status_text",
        "shipment_status", "shipment_status_name", "shipment_status_text",
        "parcel_status", "parcel_status_name", "parcel_status_text",
        "delivery_status", "delivery_status_name", "delivery_status_text",
        "display_status", "display_status_name", "display_status_text",
    ]

    valores = []
    for chave in chaves_status:
        if chave in pacote and pacote.get(chave) not in [None, ""]:
            valores.append(pacote.get(chave))

    # Fallback: procura qualquer chave que contenha status no nome.
    for chave, valor in pacote.items():
        if "status" in str(chave).lower() and valor not in [None, ""] and valor not in valores:
            valores.append(valor)

    return valores


def status_pacote_eh_entregue(status_valores):
    status_valores = status_valores if isinstance(status_valores, list) else [status_valores]
    textos_entregues = {
        "delivered",
        "delivery_done",
        "completed",
        "complete",
        "signed",
        "pod_uploaded",
        "sp_ready_collection",
        "sp_collection_collected",
        "collection_collected",
        "ready_collection",
    }

    for valor in status_valores:
        try:
            if int(valor) == 4:
                return True
        except Exception:
            pass

        texto = normalizar_status_pacote(valor)
        if texto in textos_entregues:
            return True

    return False


def status_pacote_eh_onhold(status_valores):
    """
    Identifica On Hold por texto explícito do status.

    Importante: não usar mais `status == 5` sozinho aqui, porque em algumas
    respostas da Shopee esse código aparece em pacotes que não são On Hold e
    infla absurdamente o indicador.
    """
    status_valores = status_valores if isinstance(status_valores, list) else [status_valores]
    textos_onhold = {
        "on_hold", "onhold", "hold", "held",
        "occurrence", "ocorrencia", "ocorrencia_aberta",
        "sp_on_hold", "sp_onhold", "problem", "exception",
    }

    for valor in status_valores:
        texto = normalizar_status_pacote(valor)
        if texto in textos_onhold:
            return True

    return False


def pacote_tem_ocorrencia(pacote):
    """
    Usa campos de ocorrência do detalhe do pacote para identificar On Hold.
    Na tela da Shopee existe a coluna "Número de ocorrências"; dependendo da
    resposta da API, esse valor pode vir com nomes diferentes.
    """
    if not isinstance(pacote, dict):
        return False

    chaves_ocorrencia = [
        "occurrence_count", "occurrences_count", "occurrence_num", "occurrence_number",
        "exception_count", "exceptions_count", "exception_num", "exception_number",
        "on_hold_count", "onhold_count", "hold_count",
        "abnormal_count", "abnormal_num", "issue_count", "problem_count",
        "num_occurrences", "numero_ocorrencias", "numero_de_ocorrencias",
        "occurrence", "occurrences", "exceptions", "abnormal_list", "problem_list",
    ]

    for chave in chaves_ocorrencia:
        if chave not in pacote:
            continue
        valor = pacote.get(chave)
        if valor in [None, "", "-", 0, "0"]:
            continue
        if isinstance(valor, (list, tuple, dict)):
            return len(valor) > 0
        try:
            return int(valor) > 0
        except Exception:
            texto = normalizar_status_pacote(valor)
            if texto and texto not in {"0", "none", "null", "false", "na", "n_a"}:
                return True

    # Fallback: qualquer campo que mencione ocorrência/exceção/on hold e tenha valor positivo.
    for chave, valor in pacote.items():
        chave_norm = normalizar_status_pacote(chave)
        if not any(palavra in chave_norm for palavra in ["occurrence", "ocorrencia", "exception", "onhold", "on_hold", "hold"]):
            continue
        if valor in [None, "", "-", 0, "0"]:
            continue
        if isinstance(valor, (list, tuple, dict)):
            if len(valor) > 0:
                return True
            continue
        try:
            if int(valor) > 0:
                return True
        except Exception:
            texto = normalizar_status_pacote(valor)
            if texto and texto not in {"0", "none", "null", "false", "na", "n_a"}:
                return True

    return False


def status_pacote_eh_pendente(status_valores):
    status_valores = status_valores if isinstance(status_valores, list) else [status_valores]
    textos_pendentes = {"pending", "delivering", "in_delivery", "out_for_delivery", "assigned"}

    for valor in status_valores:
        try:
            if int(valor) == 2:
                return True
        except Exception:
            pass

        texto = normalizar_status_pacote(valor)
        if texto in textos_pendentes:
            return True

    return False


def get_com_retry(url, headers, timeout=15, tentativas=2):
    ultimo_erro = None
    session = get_http_session()
    for tentativa in range(tentativas):
        try:
            resp = session.get(url, headers=headers, timeout=timeout)
            resp.raise_for_status()
            return resp
        except Exception as e:
            ultimo_erro = e
            time.sleep(0.35 * (tentativa + 1))
    raise ultimo_erro



# Campos que a API pode usar para o horário da baixa (entrega) de um pacote, do mais ao menos específico.
_CHAVES_HORARIO_BAIXA = [
    "delivered_time", "delivery_time", "complete_time", "completed_time",
    "finish_time", "finished_time", "pod_time", "signed_time", "sign_time",
    "status_update_time", "update_time", "mtime",
]


def _para_epoch(valor):
    """Converte número (segundos ou milissegundos) ou texto de data em epoch (segundos). 0 se inválido."""
    if valor in (None, "", 0, "0"):
        return 0
    try:
        n = float(valor)
        if n > 1e12:
            n /= 1000
        return int(n) if n > 946684800 else 0  # ignora valores anteriores ao ano 2000
    except (TypeError, ValueError):
        pass
    texto = str(valor).strip()
    for formato in ("%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return int(datetime.strptime(texto, formato).replace(tzinfo=FUSO_BRASIL).timestamp())
        except ValueError:
            continue
    return 0


# Comparação por palavra inteira: "assigned_time" NÃO pode casar com "sign" (era o bug da versão anterior).
_PALAVRAS_BAIXA = {"deliver", "delivered", "delivery", "complete", "completed", "finish", "finished",
                   "pod", "sign", "signed", "signature"}
_PALAVRAS_TEMPO = {"time", "at", "date", "ts", "timestamp"}


def _palavras_da_chave(chave):
    """'deliveredTime' / 'delivered_time' -> {'delivered', 'time'}"""
    texto = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(chave))
    return {p for p in re.split(r"[^a-z0-9]+", texto.lower()) if p}


_PALAVRAS_LOCAL = {"lat", "lng", "lon", "long", "latitude", "longitude", "coord", "coords", "coordinate", "coordinates", "geo", "location"}


def campos_com_cara_de_horario(pacote, agora_epoch=None, janela_dias=3):
    """Nomes dos campos do pacote cujo valor parece um horário recente (qualquer nome, para o diagnóstico)."""
    if not isinstance(pacote, dict):
        return []
    agora_epoch = agora_epoch or int(time.time())
    achados = []
    for chave, valor in pacote.items():
        epoch = _para_epoch(valor)
        if epoch and agora_epoch - janela_dias * 86400 <= epoch <= agora_epoch + 86400:
            achados.append(str(chave))
    return achados


def extrair_horario_baixa(pacote):
    """Retorna (epoch, nome_do_campo) do horário da baixa do pacote; (0, "") se a API não trouxe."""
    if not isinstance(pacote, dict):
        return 0, ""
    for chave in _CHAVES_HORARIO_BAIXA:
        epoch = _para_epoch(pacote.get(chave))
        if epoch:
            return epoch, chave
    for chave, valor in pacote.items():
        palavras = _palavras_da_chave(chave)
        if palavras & _PALAVRAS_BAIXA and palavras & _PALAVRAS_TEMPO:
            epoch = _para_epoch(valor)
            if epoch:
                return epoch, str(chave)
    return 0, ""


def _hora_brasil_de_epoch(epoch):
    return datetime.fromtimestamp(int(epoch), tz=ZoneInfo("UTC")).astimezone(FUSO_BRASIL)


def buscar_metricas_pacotes_por_at(curl_auth, at):
    base_url = base_url_do_curl(curl_auth)
    _, headers, _ = parse_curl(curl_auth)
    total = entregues = onhold = pendentes_status = 0
    baixas = []
    campo_horario = ""
    campos_tempo = []
    count = 200
    for pagina in range(1, 50):
        url = f"{base_url}/spx_delivery/admin/assignment/assignment_task/detail/order/search?pageno={pagina}&count={count}&assignment_task_id={at}"
        resp = get_com_retry(url, headers, timeout=15, tentativas=2)
        pacotes = extrair_lista_pacotes(resp.json())
        if not pacotes:
            break
        for pacote in pacotes:
            status = extrair_status_pacote(pacote)
            total += 1
            if not campos_tempo and isinstance(pacote, dict):
                campos_tempo = campos_com_cara_de_horario(pacote)[:12] or [str(k) for k in pacote if "time" in str(k).lower()][:12]
            if status_pacote_eh_entregue(status):
                entregues += 1
                epoch_baixa, campo = extrair_horario_baixa(pacote)
                if epoch_baixa:
                    baixas.append(epoch_baixa)
                    campo_horario = campo_horario or campo
            elif pacote_tem_ocorrencia(pacote) or status_pacote_eh_onhold(status):
                onhold += 1
            elif status_pacote_eh_pendente(status):
                pendentes_status += 1
        if len(pacotes) < count:
            break

    # Regra operacional: tudo que não foi entregue nem On Hold fica pendente.
    # Isso evita que status não mapeados sumam do fechamento da rota.
    pendentes = max(total - entregues - onhold, 0)
    performance = entregues / total if total else 0
    baixas_por_hora = {}
    for epoch_baixa in baixas:
        hora = _hora_brasil_de_epoch(epoch_baixa).strftime("%H")
        baixas_por_hora[hora] = baixas_por_hora.get(hora, 0) + 1
    return {
        "Total": total, "Entregues": entregues, "On Hold": onhold, "Pendentes": pendentes,
        "Performance": performance, "Performance %": f"{performance * 100:.1f}%",
        # guardamos só o resumo (não a lista de pacotes) para não inflar o que vai ao Supabase
        "Primeira Baixa": min(baixas) if baixas else 0,
        "Última Baixa": max(baixas) if baixas else 0,
        "Baixas por Hora": baixas_por_hora,
        "Campo Horário Baixa": campo_horario,
        "Campos Tempo Pacote": campos_tempo,
    }



def diagnosticar_pacotes_at(curl_auth, at):
    """Diagnóstico do horário de baixa de uma AT. Devolve só contagens e NOMES de campos (nada pessoal)."""
    base_url = base_url_do_curl(curl_auth)
    _, headers, _ = parse_curl(curl_auth)
    pacotes, count = [], 200
    for pagina in range(1, 50):
        url = f"{base_url}/spx_delivery/admin/assignment/assignment_task/detail/order/search?pageno={pagina}&count={count}&assignment_task_id={at}"
        lote = extrair_lista_pacotes(get_com_retry(url, headers, timeout=15, tentativas=2).json())
        if not lote:
            break
        pacotes.extend(lote)
        if len(lote) < count:
            break

    entregues = com_horario = 0
    campos_usados, campos_preenchidos, status_vistos, campos_local = {}, {}, {}, {}
    for pacote in pacotes:
        if isinstance(pacote, dict):
            for chave in pacote:
                if _palavras_da_chave(chave) & _PALAVRAS_LOCAL or any(t in str(chave).lower() for t in ("latitude", "longitude", "coord")):
                    campos_local[str(chave)] = campos_local.get(str(chave), 0) + 1
        status = extrair_status_pacote(pacote)
        rotulo = str(status[0]) if status else "?"
        status_vistos[rotulo] = status_vistos.get(rotulo, 0) + 1
        if not status_pacote_eh_entregue(status):
            continue
        entregues += 1
        epoch, campo = extrair_horario_baixa(pacote)
        if epoch:
            com_horario += 1
            campos_usados[campo] = campos_usados.get(campo, 0) + 1
        for chave in campos_com_cara_de_horario(pacote):
            campos_preenchidos[chave] = campos_preenchidos.get(chave, 0) + 1

    def _texto(contagem):
        return ", ".join(f"{k} ×{v}" for k, v in sorted(contagem.items(), key=lambda kv: -kv[1])) or "-"

    return {
        "AT": at, "Pacotes": len(pacotes), "Entregues": entregues,
        "Entregues com horário": com_horario, "Entregues sem horário": entregues - com_horario,
        "Campo usado": _texto(campos_usados),
        "Campos com horário nos entregues": _texto(campos_preenchidos),
        "Status dos pacotes": _texto(status_vistos),
        "Campos de localização (só nomes)": _texto(campos_local),
    }


def buscar_metricas_em_lote(curl_auth, mapa_v2, max_workers=20):
    total_ats = len(mapa_v2)
    if total_ats == 0:
        return {}
    progresso = st.progress(0)
    status_txt = st.empty()
    status_txt.info(f"Iniciando consulta de pacotes para {total_ats} ATs...")
    resultados = {}
    falhas_at = {}
    inicio_metricas = time.time()
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        tarefas = {executor.submit(buscar_metricas_pacotes_por_at, curl_auth, at): at for at in mapa_v2.keys()}
        concluidas = 0
        for future in as_completed(tarefas):
            at = tarefas[future]
            try:
                resultados[at] = future.result()
            except Exception as e:
                resultados[at] = {"Total": 0, "Entregues": 0, "On Hold": 0, "Pendentes": 0, "Performance": 0, "Performance %": "0.0%"}
                falhas_at[at] = str(e)
                log(f"Erro ao buscar pacotes da AT {at}: {e}")
            concluidas += 1
            progresso.progress(concluidas / total_ats)
            status_txt.info(f"Consultando pacotes: {concluidas}/{total_ats}")
    tempo_total = time.time() - inicio_metricas
    progresso.progress(1.0)
    status_txt.success(f"Pacotes concluídos: {total_ats}/{total_ats} ATs em {tempo_total:.1f}s")
    time.sleep(0.15)
    progresso.empty(); status_txt.empty()
    log(f"Métricas carregadas em {tempo_total:.1f}s")
    if falhas_at:
        exemplos = ", ".join(list(falhas_at)[:5])
        primeiro_erro = next(iter(falhas_at.values()))
        registrar_aviso(
            "Atualização",
            f"{len(falhas_at)} de {total_ats} ATs falharam ao consultar os pacotes e ficaram com 0 entregas "
            f"(ex.: {exemplos}). Primeiro erro: {primeiro_erro}",
            hub=st.session_state.get("hub"), nivel="erro",
            dica="Confira se o Bash/token do V2 ainda é válido e rode a atualização de novo. Esses zeros não são dados reais.",
        )
        st.warning(f"⚠️ {len(falhas_at)} AT(s) não foram consultadas e aparecem com 0 entregas. Veja o painel de problemas.")
    return resultados


def processar_rotas_v2(lista_v2, ats_desejadas=None, mapa_janelas=None):
    ats_set = set(ats_desejadas or [])
    mapa_janelas = mapa_janelas or {}
    mapa = {}
    for rota in lista_v2:
        at = str(rota.get("assignment_task_id", "")).upper().strip()
        if not at:
            continue
        if ats_set and at not in ats_set:
            continue
        try:
            total_v2 = int(rota.get("order_count") or rota.get("assigned_order_count") or 0)
        except Exception:
            total_v2 = 0
        try:
            status_v2 = int(rota.get("status") or 0)
        except Exception:
            status_v2 = 0
        try:
            complete_time_v2 = int(rota.get("complete_time") or 0)
        except Exception:
            complete_time_v2 = 0

        rota_concluida_v2 = status_v2 == 5 and complete_time_v2 > 0

        mapa[at] = {
            "AT": at, "Janela": mapa_janelas.get(at, "-"), "Driver ID": rota.get("driver_id", ""), "Motorista": rota.get("driver_name", ""),
            "Modal": rota.get("vehicle_type", ""), "Gaiola": rota.get("corridor_cage", ""), "Bairro": rota.get("neighborhood", ""),
            "Cluster": rota.get("cluster", ""), "Cidade": rota.get("city", ""), "Hora Bipada": obter_hora_bipada(rota),
            "Hora Atribuição": epoch_para_data(rota.get("driver_assigned_time", 0)), "Distância KM": rota.get("total_distance", ""),
            "Paradas": rota.get("stops_number", ""), "Station": rota.get("station_name", ""), "Telefone": "",
            "Total V2": total_v2,
            "Status V2": status_v2,
            "Complete Time V2": complete_time_v2,
            "Rota Concluida V2": rota_concluida_v2,
            "Total": 0, "Entregues": 0, "On Hold": 0, "Pendentes": 0, "Performance": 0, "Performance %": "0.0%",
        }
    return mapa


def criar_rotas_apenas_v2(mapa_v2):
    rotas = []
    for _, rota in mapa_v2.items():
        total = int(rota.get("Total") or 0)
        entregues = int(rota.get("Entregues") or 0)
        rota["Performance"] = entregues / total if total else 0
        rota["Performance %"] = f"{rota['Performance'] * 100:.1f}%"
        rotas.append(rota)
    return rotas


def calcular_metricas_janela(rotas, janela):
    rotas_janela = [r for r in rotas if str(r.get("Janela", "")).upper() == str(janela).upper()]
    total = sum(int(r.get("Total") or 0) for r in rotas_janela)
    entregues = sum(int(r.get("Entregues") or 0) for r in rotas_janela)
    pendentes = sum(int(r.get("Pendentes") or 0) for r in rotas_janela)
    onhold = sum(int(r.get("On Hold") or 0) for r in rotas_janela)
    performance = entregues / total if total else 0
    return {
        "Volume": total,
        "Entregues": entregues,
        "Pendentes": pendentes,
        "Onhold": onhold,
        "Rotas": len(rotas_janela),
        "Performance": performance,
    }


def atualizar_hub_com_rotas(hub_atual, rotas):
    total = sum(int(r.get("Total") or 0) for r in rotas)
    entregues = sum(int(r.get("Entregues") or 0) for r in rotas)
    onhold = sum(int(r.get("On Hold") or 0) for r in rotas)
    qtd_rotas = len(rotas)
    pendentes = sum(int(r.get("Pendentes") or 0) for r in rotas)
    nao_coletadas = sum(1 for r in rotas if str(r.get("Hora Bipada", "")).strip().lower() in ["não bipada", "falta bipar"])
    st.session_state.hubs[hub_atual]["Volume"] = total
    st.session_state.hubs[hub_atual]["Total de Rotas"] = qtd_rotas
    st.session_state.hubs[hub_atual]["Pendentes"] = pendentes
    st.session_state.hubs[hub_atual]["Pacotes em Rota de Entrega"] = pendentes
    st.session_state.hubs[hub_atual]["Entregues"] = entregues
    st.session_state.hubs[hub_atual]["Onhold"] = onhold
    st.session_state.hubs[hub_atual]["Não Coletadas"] = nao_coletadas

    metricas_am = calcular_metricas_janela(rotas, "AM")
    metricas_pm = calcular_metricas_janela(rotas, "PM")
    st.session_state.hubs[hub_atual]["Volume AM"] = metricas_am["Volume"]
    st.session_state.hubs[hub_atual]["Entregues AM"] = metricas_am["Entregues"]
    st.session_state.hubs[hub_atual]["Pendentes AM"] = metricas_am["Pendentes"]
    st.session_state.hubs[hub_atual]["Onhold AM"] = metricas_am["Onhold"]
    st.session_state.hubs[hub_atual]["Rotas AM"] = metricas_am["Rotas"]
    st.session_state.hubs[hub_atual]["Performance AM"] = metricas_am["Performance"]
    st.session_state.hubs[hub_atual]["Volume PM"] = metricas_pm["Volume"]
    st.session_state.hubs[hub_atual]["Entregues PM"] = metricas_pm["Entregues"]
    st.session_state.hubs[hub_atual]["Pendentes PM"] = metricas_pm["Pendentes"]
    st.session_state.hubs[hub_atual]["Onhold PM"] = metricas_pm["Onhold"]
    st.session_state.hubs[hub_atual]["Rotas PM"] = metricas_pm["Rotas"]
    st.session_state.hubs[hub_atual]["Performance PM"] = metricas_pm["Performance"]

    st.session_state.hubs[hub_atual]["Última Atualização"] = agora_brasil().strftime("%d/%m/%Y %H:%M")


# =========================================================
# HISTÓRICO / INTELIGÊNCIA OPERACIONAL
# =========================================================

def motorista_valido_para_historico(rota):
    nome = str(rota.get("Motorista", "") or "").strip()
    if not nome:
        return False
    nome_upper = nome.upper()
    bloqueados = ["NÃO BIPADA", "NAO BIPADA", "SEM MOTORISTA", "SEM DRIVER", "SEM ATRIBUIÇÃO", "SEM ATRIBUICAO"]
    return nome_upper not in bloqueados


def performance_rota_percentual(rota):
    try:
        total = int(rota.get("Total") or 0)
        entregues = int(rota.get("Entregues") or 0)
        if total > 0:
            return round((entregues / total) * 100, 2)
    except Exception:
        pass
    try:
        perf = rota.get("Performance %", rota.get("Performance", 0))
        if isinstance(perf, str):
            return round(float(perf.replace("%", "").replace(",", ".").strip()), 2)
        perf_float = float(perf)
        if perf_float <= 1:
            perf_float *= 100
        return round(perf_float, 2)
    except Exception:
        return 0.0


def montar_linhas_historico_driver(hub, rotas, limite_ofensor=95.0):
    hoje = agora_brasil().date()
    iso = hoje.isocalendar()
    linhas = []

    for rota in rotas or []:
        if not motorista_valido_para_historico(rota):
            continue

        at = str(rota.get("AT", "") or "").strip().upper()
        if not at:
            continue

        total = int(rota.get("Total") or 0)
        entregues = int(rota.get("Entregues") or 0)
        on_hold = int(rota.get("On Hold") or 0)
        pendentes = int(rota.get("Pendentes") or 0)
        performance = performance_rota_percentual(rota)
        hora_bipada = str(rota.get("Hora Bipada", "") or "").strip()
        nao_coletada = hora_bipada.lower() in ["não bipada", "nao bipada", "falta bipar", ""]
        ofensora = bool(total > 0 and performance < float(limite_ofensor or 95.0))

        historico_id = f"{hoje.isoformat()}_{hub}_{at}"
        linhas.append({
            "historico_id": historico_id,
            "data": hoje.isoformat(),
            "semana": int(iso.week),
            "mes": int(hoje.month),
            "ano": int(hoje.year),
            "hub": hub,
            "janela": str(rota.get("Janela", "-") or "-"),
            "driver_id": str(rota.get("Driver ID", "") or ""),
            "motorista": str(rota.get("Motorista", "") or "").strip().title(),
            "at": at,
            "gaiola": str(rota.get("Gaiola", "") or ""),
            "cluster": str(rota.get("Cluster", "") or ""),
            "modalidade": str(rota.get("Modal", "") or ""),
            "volume": total,
            "entregues": entregues,
            "on_hold": on_hold,
            "pendentes": pendentes,
            "performance": performance,
            "ofensora": ofensora,
            "nao_coletada": nao_coletada,
            "atualizado_por": st.session_state.get("usuario_login", ""),
            "atualizado_em": agora_brasil().isoformat(),
        })

    return linhas


def salvar_historico_driver_supabase(hub, rotas, limite_ofensor=95.0):
    """Salva snapshot diário por AT/motorista no Supabase sem apagar histórico anterior."""
    try:
        sb = get_supabase()
        if not sb:
            registrar_aviso("Histórico", "Supabase não configurado: histórico do driver NÃO foi salvo.", nivel="aviso")
            return False

        linhas = montar_linhas_historico_driver(hub, rotas, limite_ofensor=limite_ofensor)
        if not linhas:
            registrar_aviso("Histórico", "Nenhuma rota válida para salvar no histórico (motoristas não bipados ou sem AT).", hub=hub, nivel="aviso")
            return False

        # Envia em lotes para evitar payload grande.
        for i in range(0, len(linhas), 300):
            lote = linhas[i:i+300]
            sb.table(SUPABASE_TABLE_HISTORICO_DRIVER).upsert(lote, on_conflict="historico_id").execute()

        safe_log(f"Histórico salvo: {len(linhas)} rotas do {hub}.")
        return True
    except Exception as e:
        registrar_aviso("Histórico", f"Erro ao salvar o histórico: {e}", hub=hub, nivel="erro", dica="Verifique a tabela historico_driver no Supabase.")
        return False




def salvar_fechamento_driver_supabase(hub, rotas, limite_ofensor=95.0, data_fechamento=None, origem="manual"):
    """
    Salva o fechamento oficial do dia em uma tabela separada.
    A chave historico_id evita duplicidade: se salvar novamente no mesmo dia,
    a linha da mesma AT é atualizada em vez de duplicada.
    """
    try:
        sb = get_supabase()
        if not sb:
            registrar_aviso("Fechamento", "Supabase não configurado: fechamento NÃO foi salvo.", nivel="aviso")
            return False

        data_ref = data_fechamento or agora_brasil().date()
        linhas_base = montar_linhas_historico_driver(hub, rotas, limite_ofensor=limite_ofensor)
        linhas = []

        for linha in linhas_base:
            at = str(linha.get("at", "") or "").strip().upper()
            if not at:
                continue

            linha["data"] = data_ref.isoformat()
            iso = data_ref.isocalendar()
            linha["semana"] = int(iso.week)
            linha["mes"] = int(data_ref.month)
            linha["ano"] = int(data_ref.year)
            linha["historico_id"] = f"{data_ref.isoformat()}_{hub}_{at}"
            linha["origem"] = origem
            linha["fechado_por"] = st.session_state.get("usuario_login", "")
            linha["fechado_em"] = agora_brasil().isoformat()
            linha["atualizado_em"] = agora_brasil().isoformat()
            linhas.append(linha)

        if not linhas:
            registrar_aviso("Fechamento", "Nenhuma rota válida para salvar no fechamento.", hub=hub, nivel="aviso")
            return False

        for i in range(0, len(linhas), 300):
            lote = linhas[i:i+300]
            sb.table(SUPABASE_TABLE_FECHAMENTO_DRIVER).upsert(lote, on_conflict="historico_id").execute()

        chave_sessao = f"fechamento_salvo_{hub}_{data_ref.isoformat()}"
        st.session_state[chave_sessao] = True
        safe_log(f"Fechamento salvo: {len(linhas)} rotas do {hub} em {data_ref.strftime('%d/%m/%Y')}.")
        return True

    except Exception as e:
        registrar_aviso("Fechamento", f"Erro ao salvar o fechamento: {e}", hub=hub, nivel="erro", dica="Verifique a tabela historico_fechamento_driver no Supabase.")
        return False


def fechamento_ja_existe_supabase(hub, data_ref=None):
    """Verifica se já existe fechamento salvo para o hub/data."""
    try:
        sb = get_supabase()
        if not sb:
            return False
        data_ref = data_ref or agora_brasil().date()
        resp = (
            sb.table(SUPABASE_TABLE_FECHAMENTO_DRIVER)
            .select("historico_id")
            .eq("hub", hub)
            .eq("data", data_ref.isoformat())
            .limit(1)
            .execute()
        )
        return bool(resp.data)
    except Exception as e:
        registrar_aviso("Fechamento", f"Não consegui verificar se o fechamento do dia já existe: {e}", hub=hub, nivel="aviso")
        return False


def auto_salvar_fechamento_driver(hub, limite_ofensor=95.0):
    """
    Tenta salvar automaticamente no fim do dia.
    Observação: em Streamlit isso roda quando o app estiver aberto ou receber interação.
    Para execução garantida às 23:50, é necessário agendador externo/Streamlit sempre ativo.
    """
    try:
        agora = agora_brasil()
        if agora.hour < FECHAMENTO_AUTO_HORA or (agora.hour == FECHAMENTO_AUTO_HORA and agora.minute < FECHAMENTO_AUTO_MINUTO):
            return False

        chave_sessao = f"fechamento_salvo_{hub}_{agora.date().isoformat()}"
        if st.session_state.get(chave_sessao):
            return False

        rotas = st.session_state.rotas_por_hub.get(hub, [])
        if not rotas:
            return False

        if fechamento_ja_existe_supabase(hub, agora.date()):
            st.session_state[chave_sessao] = True
            return False

        return salvar_fechamento_driver_supabase(
            hub,
            rotas,
            limite_ofensor=limite_ofensor,
            data_fechamento=agora.date(),
            origem="automatico"
        )
    except Exception as e:
        registrar_aviso("Fechamento", f"Erro no fechamento automático: {e}", hub=hub, nivel="erro")
        return False


def carregar_fechamento_driver_supabase(hub, dias=35):
    try:
        sb = get_supabase()
        if not sb:
            return []
        data_min = (agora_brasil().date() - pd.Timedelta(days=int(dias))).isoformat() if pd is not None else None
        query = sb.table(SUPABASE_TABLE_FECHAMENTO_DRIVER).select("*").eq("hub", hub)
        if data_min:
            query = query.gte("data", data_min)
        resp = query.order("data", desc=True).execute()
        return resp.data or []
    except Exception as e:
        registrar_aviso("Inteligência", f"Não consegui carregar o fechamento: {e}", hub=hub, nivel="erro", dica="Os gráficos de histórico podem estar incompletos.")
        return []


def carregar_historico_driver_supabase(hub, dias=35):
    try:
        sb = get_supabase()
        if not sb:
            return []
        data_min = (agora_brasil().date() - pd.Timedelta(days=int(dias))).isoformat() if pd is not None else None
        query = sb.table(SUPABASE_TABLE_HISTORICO_DRIVER).select("*").eq("hub", hub)
        if data_min:
            query = query.gte("data", data_min)
        resp = query.order("data", desc=True).execute()
        return resp.data or []
    except Exception as e:
        registrar_aviso("Inteligência", f"Não consegui carregar o histórico: {e}", hub=hub, nivel="erro", dica="Os gráficos de histórico podem estar incompletos.")
        return []


def preparar_df_historico(hub, dias):
    if pd is None:
        return None
    dados = carregar_fechamento_driver_supabase(hub, dias=dias)
    df = pd.DataFrame(dados)
    if df.empty:
        return df

    for col in ["volume", "entregues", "on_hold", "pendentes", "semana", "mes", "ano"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    if "performance" in df.columns:
        df["performance"] = pd.to_numeric(df["performance"], errors="coerce").fillna(0.0)
    if "data" in df.columns:
        df["data"] = pd.to_datetime(df["data"], errors="coerce").dt.date
    if "ofensora" in df.columns:
        df["ofensora"] = df["ofensora"].fillna(False).astype(bool)
    if "nao_coletada" in df.columns:
        df["nao_coletada"] = df["nao_coletada"].fillna(False).astype(bool)

    # Correção da Inteligência:
    # se a mesma AT foi salva mais de uma vez no histórico, mantém só a mais recente.
    try:
        if "atualizado_em" in df.columns:
            df["_ordem_atualizacao"] = pd.to_datetime(df["atualizado_em"], errors="coerce")
        elif "fechado_em" in df.columns:
            df["_ordem_atualizacao"] = pd.to_datetime(df["fechado_em"], errors="coerce")
        else:
            df["_ordem_atualizacao"] = pd.Timestamp.min

        chaves_dedup = [c for c in ["hub", "at"] if c in df.columns]
        if chaves_dedup:
            df = (
                df.sort_values("_ordem_atualizacao")
                  .drop_duplicates(subset=chaves_dedup, keep="last")
                  .drop(columns=["_ordem_atualizacao"], errors="ignore")
            )
    except Exception:
        pass

    return df




def montar_indice_confiabilidade(df):
    """Monta o índice de confiabilidade dos motoristas com base no histórico selecionado."""
    if pd is None or df is None or df.empty:
        return pd.DataFrame() if pd is not None else None

    base = df.copy()
    if "driver_id" not in base.columns:
        base["driver_id"] = ""
    if "motorista" not in base.columns:
        base["motorista"] = ""

    for col in ["volume", "entregues", "on_hold", "pendentes"]:
        if col not in base.columns:
            base[col] = 0
    if "performance" not in base.columns:
        base["performance"] = 0.0
    if "ofensora" not in base.columns:
        base["ofensora"] = False

    agrupado = (
        base.groupby(["driver_id", "motorista"], dropna=False)
        .agg(
            rotas=("at", "nunique"),
            dias_trabalhados=("data", "nunique"),
            ultima_data=("data", "max"),
            volume=("volume", "sum"),
            entregues=("entregues", "sum"),
            on_hold=("on_hold", "sum"),
            pendentes=("pendentes", "sum"),
            ofensores=("ofensora", "sum"),
            performance_media=("performance", "mean"),
        )
        .reset_index()
    )

    agrupado["performance_media"] = pd.to_numeric(agrupado["performance_media"], errors="coerce").fillna(0.0)
    agrupado["rotas"] = pd.to_numeric(agrupado["rotas"], errors="coerce").fillna(0).astype(int)
    agrupado["ofensores"] = pd.to_numeric(agrupado["ofensores"], errors="coerce").fillna(0).astype(int)
    agrupado["volume"] = pd.to_numeric(agrupado["volume"], errors="coerce").fillna(0).astype(int)
    agrupado["pendentes"] = pd.to_numeric(agrupado["pendentes"], errors="coerce").fillna(0).astype(int)
    agrupado["on_hold"] = pd.to_numeric(agrupado["on_hold"], errors="coerce").fillna(0).astype(int)

    agrupado["% ofensores"] = ((agrupado["ofensores"] / agrupado["rotas"].replace(0, 1)) * 100).round(1)
    agrupado["% pendentes"] = ((agrupado["pendentes"] / agrupado["volume"].replace(0, 1)) * 100).round(1)
    agrupado["% on hold"] = ((agrupado["on_hold"] / agrupado["volume"].replace(0, 1)) * 100).round(1)

    def calcular_linha(row):
        perf = float(row.get("performance_media", 0) or 0)
        ofensores = int(row.get("ofensores", 0) or 0)
        rotas = max(int(row.get("rotas", 0) or 0), 1)
        pct_of = float(row.get("% ofensores", 0) or 0)
        pct_pend = float(row.get("% pendentes", 0) or 0)
        pct_oh = float(row.get("% on hold", 0) or 0)

        nota = 100.0
        # Performance pesa mais: quanto mais distante de 98%, maior a perda.
        nota -= max(0.0, 98.0 - perf) * 1.7
        # Reincidência pesa muito, porque o objetivo é apoiar o planejamento.
        nota -= min(32.0, ofensores * 7.5)
        nota -= min(18.0, pct_of * 0.30)
        # Pendentes recorrentes e On Hold também entram, mas com peso menor.
        nota -= min(16.0, pct_pend * 0.90)
        nota -= min(8.0, pct_oh * 0.35)
        # Bônus pequeno para consistência: várias rotas, sem ofensor e média alta.
        if perf >= 98.0 and ofensores == 0 and rotas >= 3:
            nota += min(5.0, rotas * 0.5)

        nota = max(0.0, min(100.0, nota))
        if nota >= 90:
            faixa = "🟢 Confiável"
            recomendacao = "Prioridade positiva para escala"
        elif nota >= 75:
            faixa = "🟡 Atenção"
            recomendacao = "Acompanhar na operação"
        else:
            faixa = "🔴 Alto risco"
            recomendacao = "Avaliar antes de escalar"
        return pd.Series([round(nota, 1), faixa, recomendacao])

    agrupado[["Índice", "Classificação", "Recomendação"]] = agrupado.apply(calcular_linha, axis=1)
    agrupado["performance_media"] = agrupado["performance_media"].round(1)
    agrupado = agrupado.sort_values(["Índice", "performance_media", "rotas"], ascending=[False, False, False])
    return agrupado






def render_inteligencia_operacional(hub):
    html(f'<div class="section-title">📈 Inteligência Operacional - {hub}</div>')
    st.caption("Base oficial de fechamento diário: reutilização semanal, reincidência de ofensores e índice de confiabilidade a partir dos fechamentos salvos.")

    if pd is None:
        st.error("Para usar este módulo, instale pandas no projeto.")
        return

    rotas_atuais = st.session_state.rotas_por_hub.get(hub, [])
    col_f1, col_f2, col_f3 = st.columns([1, 1, 1.35])
    with col_f1:
        dias = st.selectbox("Período", [7, 14, 30, 60, 90], index=2, format_func=lambda x: f"Últimos {x} dias", key=f"hist_dias_{hub}")
    with col_f2:
        limite_ofensor = st.number_input("Limite para ofensor (%)", min_value=0.0, max_value=100.0, value=95.0, step=1.0, key=f"hist_limite_{hub}")
    with col_f3:
        if st.button("🌙 Salvar fechamento do dia", type="primary", key=f"salvar_fechamento_manual_{hub}", use_container_width=True):
            if salvar_fechamento_driver_supabase(hub, rotas_atuais, limite_ofensor=limite_ofensor, origem="manual"):
                st.success("Fechamento do dia salvo na Inteligência.")
            else:
                st.warning("Não foi possível salvar o fechamento. Verifique a tabela historico_fechamento_driver no Supabase.")

    auto_salvar_fechamento_driver(hub, limite_ofensor=limite_ofensor)
    st.caption(f"O fechamento automático tenta salvar a partir de {FECHAMENTO_AUTO_HORA:02d}:{FECHAMENTO_AUTO_MINUTO:02d}, quando o app estiver aberto ou receber interação. O botão acima permite salvar manualmente o fechamento oficial do dia.")

    df = preparar_df_historico(hub, dias)
    if df is None or df.empty:
        st.info("Ainda não há fechamento salvo para este hub. Clique em Salvar fechamento do dia para iniciar a base limpa a partir de hoje.")
        return

    # Recalcula ofensor conforme o limite selecionado para visualização.
    df["ofensora"] = df["performance"] < float(limite_ofensor)

    total_rotas = len(df)
    drivers_unicos = df["driver_id"].replace("", pd.NA).dropna().nunique() if "driver_id" in df.columns else df["motorista"].nunique()
    total_ofensoras = int(df["ofensora"].sum())
    perf_media = float(df["performance"].mean()) if total_rotas else 0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Rotas no histórico", f"{total_rotas:,}".replace(",", "."))
    c2.metric("Motoristas únicos", f"{drivers_unicos:,}".replace(",", "."))
    c3.metric("Vezes ofensor", f"{total_ofensoras:,}".replace(",", "."))
    c4.metric("Performance média", f"{perf_media:.1f}%")

    # Navegação interna da Inteligência:
    # renderiza somente um módulo por vez para impedir o empilhamento após interações.
    chave_modulo_intel = f"modulo_inteligencia_{hub}"
    if chave_modulo_intel not in st.session_state:
        st.session_state[chave_modulo_intel] = "confiabilidade"

    modulos_intel = [
        ("confiabilidade", "🧭 Confiabilidade"),
        ("reuso", "🔁 Reutilização"),
        ("ofensores", "🔥 Ofensores"),
        ("motorista", "👤 Motorista"),
        ("base", "📄 Base"),
    ]

    cols_modulos = st.columns(5)
    for col_modulo, (valor_modulo, rotulo_modulo) in zip(cols_modulos, modulos_intel):
        with col_modulo:
            tipo_botao = "primary" if st.session_state[chave_modulo_intel] == valor_modulo else "secondary"
            if st.button(
                rotulo_modulo,
                key=f"btn_inteligencia_{hub}_{valor_modulo}",
                type=tipo_botao,
                use_container_width=True
            ):
                st.session_state[chave_modulo_intel] = valor_modulo
                st.rerun()

    modulo_intel_ativo = st.session_state[chave_modulo_intel]

    if modulo_intel_ativo == "confiabilidade":
        html('<div class="section-title">🧭 Índice de Confiabilidade</div>')
        st.caption("Nota calculada com base em performance média, reincidência como ofensor, pendentes, On Hold e consistência no período selecionado.")
        indice = montar_indice_confiabilidade(df)
        if indice is None or indice.empty:
            st.info("Ainda não há dados suficientes para calcular o índice de confiabilidade.")
        else:
            qtd_confiavel = int((indice["Classificação"] == "🟢 Confiável").sum())
            qtd_atencao = int((indice["Classificação"] == "🟡 Atenção").sum())
            qtd_risco = int((indice["Classificação"] == "🔴 Alto risco").sum())
            media_indice = float(indice["Índice"].mean()) if len(indice) else 0
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("🟢 Confiáveis", f"{qtd_confiavel:,}".replace(",", "."))
            k2.metric("🟡 Atenção", f"{qtd_atencao:,}".replace(",", "."))
            k3.metric("🔴 Alto risco", f"{qtd_risco:,}".replace(",", "."))
            k4.metric("Média do índice", f"{media_indice:.1f}")

            filtro_confianca = st.selectbox(
                "Filtrar classificação",
                ["Todos", "🟢 Confiável", "🟡 Atenção", "🔴 Alto risco"],
                key=f"filtro_confianca_{hub}"
            )
            exibicao_indice = indice.copy()
            if filtro_confianca != "Todos":
                exibicao_indice = exibicao_indice[exibicao_indice["Classificação"] == filtro_confianca]

            cols_indice = [
                "Índice", "Classificação", "Recomendação", "driver_id", "motorista", "rotas", "dias_trabalhados",
                "performance_media", "ofensores", "% ofensores", "volume", "pendentes", "% pendentes", "on_hold", "% on hold", "ultima_data"
            ]
            cols_indice = [c for c in cols_indice if c in exibicao_indice.columns]
            st.dataframe(exibicao_indice[cols_indice].rename(columns={
                "driver_id": "Driver ID",
                "motorista": "Motorista",
                "rotas": "Rotas",
                "dias_trabalhados": "Dias trabalhados",
                "performance_media": "Performance média",
                "ofensores": "Vezes ofensor",
                "volume": "Volume",
                "pendentes": "Pendentes",
                "on_hold": "On Hold",
                "ultima_data": "Última data"
            }), use_container_width=True, hide_index=True)

            st.download_button(
                "📥 Exportar índice de confiabilidade",
                data=indice.to_csv(index=False, sep=";", encoding="utf-8-sig"),
                file_name=f"{hub}_indice_confiabilidade_{agora_brasil().strftime('%d-%m-%Y')}.csv",
                mime="text/csv",
                key=f"csv_indice_confiabilidade_{hub}",
                type="primary"
            )

    elif modulo_intel_ativo == "reuso":
        html('<div class="section-title">🔁 Motoristas reutilizados na semana</div>')
        df_reuso = df.copy()
        if "driver_id" not in df_reuso.columns:
            df_reuso["driver_id"] = ""
        agrupado = (
            df_reuso.groupby(["ano", "semana", "driver_id", "motorista"], dropna=False)
            .agg(
                rotas=("at", "nunique"),
                dias_trabalhados=("data", "nunique"),
                volume=("volume", "sum"),
                entregues=("entregues", "sum"),
                on_hold=("on_hold", "sum"),
                ofensores=("ofensora", "sum"),
                performance_media=("performance", "mean"),
            )
            .reset_index()
        )
        agrupado["performance_media"] = agrupado["performance_media"].round(1)
        agrupado["% ofensores"] = ((agrupado["ofensores"] / agrupado["rotas"].replace(0, 1)) * 100).round(1)
        agrupado = agrupado.sort_values(["ano", "semana", "rotas", "performance_media"], ascending=[False, False, False, False])
        st.dataframe(agrupado.rename(columns={
            "ano":"Ano", "semana":"Semana", "driver_id":"Driver ID", "motorista":"Motorista",
            "rotas":"Rotas", "dias_trabalhados":"Dias", "volume":"Volume", "entregues":"Entregues",
            "on_hold":"On Hold", "ofensores":"Vezes ofensor", "performance_media":"Performance média"
        }), use_container_width=True, hide_index=True)
        st.download_button(
            "📥 Exportar reutilização semanal",
            data=agrupado.to_csv(index=False, sep=";", encoding="utf-8-sig"),
            file_name=f"{hub}_reutilizacao_semanal_{agora_brasil().strftime('%d-%m-%Y')}.csv",
            mime="text/csv",
            key=f"csv_reuso_{hub}",
            type="primary"
        )

    elif modulo_intel_ativo == "ofensores":
        html('<div class="section-title">🔥 Histórico de ofensores</div>')
        df_of = df[df["ofensora"]].copy()
        if df_of.empty:
            st.success("Nenhuma rota ofensora no período selecionado.")
        else:
            t1, t2, t3 = st.tabs(["Dia", "Semana", "Mês"])
            with t1:
                por_dia = (
                    df_of.groupby(["data", "driver_id", "motorista"], dropna=False)
                    .agg(vezes_ofensor=("at", "nunique"), volume=("volume", "sum"), performance_media=("performance", "mean"))
                    .reset_index()
                    .sort_values(["data", "vezes_ofensor"], ascending=[False, False])
                )
                por_dia["performance_media"] = por_dia["performance_media"].round(1)
                st.dataframe(por_dia.rename(columns={"data":"Data", "driver_id":"Driver ID", "motorista":"Motorista", "vezes_ofensor":"Vezes ofensor", "performance_media":"Performance média"}), use_container_width=True, hide_index=True)
            with t2:
                por_semana = (
                    df_of.groupby(["ano", "semana", "driver_id", "motorista"], dropna=False)
                    .agg(vezes_ofensor=("at", "nunique"), volume=("volume", "sum"), performance_media=("performance", "mean"))
                    .reset_index()
                    .sort_values(["ano", "semana", "vezes_ofensor"], ascending=[False, False, False])
                )
                por_semana["performance_media"] = por_semana["performance_media"].round(1)
                st.dataframe(por_semana.rename(columns={"ano":"Ano", "semana":"Semana", "driver_id":"Driver ID", "motorista":"Motorista", "vezes_ofensor":"Vezes ofensor", "performance_media":"Performance média"}), use_container_width=True, hide_index=True)
            with t3:
                por_mes = (
                    df_of.groupby(["ano", "mes", "driver_id", "motorista"], dropna=False)
                    .agg(vezes_ofensor=("at", "nunique"), volume=("volume", "sum"), performance_media=("performance", "mean"))
                    .reset_index()
                    .sort_values(["ano", "mes", "vezes_ofensor"], ascending=[False, False, False])
                )
                por_mes["performance_media"] = por_mes["performance_media"].round(1)
                st.dataframe(por_mes.rename(columns={"ano":"Ano", "mes":"Mês", "driver_id":"Driver ID", "motorista":"Motorista", "vezes_ofensor":"Vezes ofensor", "performance_media":"Performance média"}), use_container_width=True, hide_index=True)

    elif modulo_intel_ativo == "motorista":
        html('<div class="section-title">👤 Ficha do motorista</div>')
        motoristas = sorted(df["motorista"].dropna().unique().tolist())
        motorista_sel = st.selectbox("Selecione o motorista", motoristas, key=f"hist_motorista_{hub}")
        detalhe = df[df["motorista"] == motorista_sel].sort_values("data", ascending=False)
        if not detalhe.empty:
            # Garante que a ficha não conte a mesma AT duas vezes.
            # Primeiro remove duplicidade exata do mesmo fechamento.
            chaves_detalhe = [c for c in ["data", "hub", "at", "driver_id"] if c in detalhe.columns]
            if chaves_detalhe:
                detalhe = detalhe.drop_duplicates(subset=chaves_detalhe, keep="last")

            # Depois remove AT repetida do mesmo motorista em datas diferentes,
            # mantendo sempre o registro mais recente. Isso evita marcar ofensor
            # por uma AT antiga duplicada no histórico.
            if "at" in detalhe.columns:
                if "data" in detalhe.columns:
                    detalhe = detalhe.sort_values("data", ascending=True)
                detalhe = detalhe.drop_duplicates(subset=["at"], keep="last")
                detalhe = detalhe.sort_values("data", ascending=False) if "data" in detalhe.columns else detalhe

            rotas = len(detalhe)
            volume = int(detalhe["volume"].sum())
            media = float(detalhe["performance"].mean())
            ofens = int(detalhe["ofensora"].sum())
            m1, m2, m3, m4 = st.columns(4)
            indice_motorista = montar_indice_confiabilidade(detalhe)
            indice_txt = "-"
            classe_txt = "-"
            if indice_motorista is not None and not indice_motorista.empty:
                indice_txt = f"{float(indice_motorista.iloc[0].get('Índice', 0)):.1f}"
                classe_txt = str(indice_motorista.iloc[0].get("Classificação", "-"))

            m1.metric("Rotas", rotas)
            m2.metric("Volume", f"{volume:,}".replace(",", "."))
            m3.metric("Performance média", f"{media:.1f}%")
            m4.metric("Índice", indice_txt)
            st.info(f"Classificação do motorista: **{classe_txt}** | Vezes ofensor no período: **{ofens}**")
            cols = ["data", "janela", "at", "gaiola", "volume", "entregues", "on_hold", "pendentes", "performance", "ofensora"]
            cols = [c for c in cols if c in detalhe.columns]
            st.dataframe(detalhe[cols].rename(columns={
                "data":"Data", "janela":"Janela", "at":"AT", "gaiola":"Gaiola", "volume":"Volume",
                "entregues":"Entregues", "on_hold":"On Hold", "pendentes":"Pendentes", "performance":"Performance", "ofensora":"Ofensor"
            }), use_container_width=True, hide_index=True)

    elif modulo_intel_ativo == "base":
        html('<div class="section-title">📄 Base histórica completa</div>')
        cols = ["data", "hub", "janela", "driver_id", "motorista", "at", "gaiola", "cluster", "modalidade", "volume", "entregues", "on_hold", "pendentes", "performance", "ofensora", "nao_coletada"]
        cols = [c for c in cols if c in df.columns]
        st.dataframe(df[cols].sort_values(["data", "motorista"], ascending=[False, True]), use_container_width=True, hide_index=True)
        st.download_button(
            "📥 Exportar base histórica completa",
            data=df[cols].to_csv(index=False, sep=";", encoding="utf-8-sig"),
            file_name=f"{hub}_historico_driver_{agora_brasil().strftime('%d-%m-%Y')}.csv",
            mime="text/csv",
            key=f"csv_hist_base_{hub}",
            type="primary"
        )


def ordenar_rotas(rotas, campo_ordenacao, ordem_desc):
    rotas_exibicao = rotas.copy()
    if campo_ordenacao == "Performance":
        rotas_exibicao.sort(key=lambda x: float(x.get("Performance", 0)), reverse=ordem_desc)
    elif campo_ordenacao == "Hora Bipada":
        rotas_exibicao.sort(key=lambda x: str(x.get("Hora Bipada", "")), reverse=ordem_desc)
    elif campo_ordenacao == "Última baixa":
        rotas_exibicao.sort(key=lambda x: int(x.get("Última Baixa") or 0), reverse=ordem_desc)
    elif campo_ordenacao == "Motorista":
        rotas_exibicao.sort(key=lambda x: str(x.get("Motorista", "")), reverse=ordem_desc)
    elif campo_ordenacao == "Janela":
        rotas_exibicao.sort(key=lambda x: str(x.get("Janela", "")), reverse=ordem_desc)
    elif campo_ordenacao == "AT":
        rotas_exibicao.sort(key=lambda x: str(x.get("AT", "")), reverse=ordem_desc)
    elif campo_ordenacao == "Total":
        rotas_exibicao.sort(key=lambda x: int(x.get("Total", 0)), reverse=ordem_desc)
    elif campo_ordenacao == "Entregues":
        rotas_exibicao.sort(key=lambda x: int(x.get("Entregues", 0)), reverse=ordem_desc)
    elif campo_ordenacao == "Pendentes":
        rotas_exibicao.sort(key=lambda x: int(x.get("Pendentes", 0)), reverse=ordem_desc)
    elif campo_ordenacao == "Taxa esperada":
        rotas_exibicao.sort(key=lambda x: -1 if calcular_taxa_esperada_entrega(x) is None else calcular_taxa_esperada_entrega(x), reverse=ordem_desc)
    elif campo_ordenacao == "Progresso":
        rotas_exibicao.sort(key=lambda x: calcular_percentual_progresso(x), reverse=ordem_desc)
    return rotas_exibicao

# =========================================================
# SIDEBAR CORRIGIDA - NÃO COLOCAR DENTRO DE ASPAS
# =========================================================
menu_dashboard_active = "active" if st.session_state.tela == "home" else ""
menu_consolidado_active = "active" if st.session_state.tela == "consolidado" else ""
menu_admin_active = "active" if st.session_state.tela == "admin" else ""
tema_atual_url = "dark" if st.session_state.get("tema_escuro", False) else "light"
tema_destino_url = "light" if st.session_state.get("tema_escuro", False) else "dark"
tema_label = "Tema claro" if st.session_state.get("tema_escuro", False) else "Tema escuro"
tela_menu_atual = st.session_state.get("tela", "home")
hub_menu_atual = st.session_state.get("hub", "LPE-12")

menu_consolidado_link = ""
if usuario_pode_ver_consolidado():
    menu_consolidado_link = (
        f'<a class="fixed-menu-btn {menu_consolidado_active}" '
        f'href="?{auth_query("tela=consolidado&theme=" + tema_atual_url)}" '
        f'target="_self">Consolidado</a>'
    )

menu_admin_link = ""
if usuario_logado_eh_gestao():
    menu_admin_link = (
        f'<a class="fixed-menu-btn {menu_admin_active}" '
        f'href="?{auth_query("tela=admin&theme=" + tema_atual_url)}" '
        f'target="_self">Usuários</a>'
    )

nome_sidebar = str(st.session_state.get("usuario_nome", "Usuário")).replace("<", "").replace(">", "")
perfil_sidebar = str(st.session_state.get("perfil", "")).upper().replace("<", "").replace(">", "")
hub_sidebar = str(st.session_state.get("hub_permitido", "")).replace("<", "").replace(">", "")

sidebar_items = []
sidebar_items.append('<div class="fixed-sidebar">')
sidebar_items.append(f'<img src="data:image/png;base64,{logo64}">')
sidebar_items.append(
    f'<a class="fixed-menu-btn {menu_dashboard_active}" '
    f'href="?{auth_query("tela=home&theme=" + tema_atual_url)}" '
    f'target="_self">Dashboard</a>'
)
if menu_consolidado_link:
    sidebar_items.append(menu_consolidado_link)
if menu_admin_link:
    sidebar_items.append(menu_admin_link)
sidebar_items.append('<div class="theme-sidebar-title">Aparência</div>')
sidebar_items.append(
    f'<a class="fixed-menu-btn theme-btn" '
    f'href="?{auth_query("tela=" + tela_menu_atual + "&hub=" + hub_menu_atual + "&theme=" + tema_destino_url)}" '
    f'target="_self">{tema_label}</a>'
)
sidebar_items.append(
    f'<a class="fixed-menu-btn" '
    f'href="?{auth_query("tela=logout")}" '
    f'target="_self">Sair</a>'
)
sidebar_items.append(f'<div class="fixed-footer">{nome_sidebar}<br><small>{perfil_sidebar} - {hub_sidebar}</small></div>')
sidebar_items.append('</div>')
sidebar_markup = "".join(sidebar_items)

aplicar_estilos()
st.markdown(sidebar_markup, unsafe_allow_html=True)

if st.session_state.get("tema_escuro", False):
    # Ativa os tokens escuros definidos em style.css (seção "TEMA ESCURO").
    st.markdown('<div class="tema-escuro-marker"></div>', unsafe_allow_html=True)

# =========================================================
# TELAS
# =========================================================

try:
    _dialogo_detalhes = st.dialog("Detalhes da AT", width="large")
except TypeError:  # Streamlit antigo, sem o parâmetro width
    _dialogo_detalhes = st.dialog("Detalhes da AT")


def _linha_tempo_item(titulo, valor, destaque=""):
    return (f'<div class="det-tl-item {destaque}"><span class="det-tl-dot"></span>'
            f'<div><div class="det-tl-t">{_escapar_html(titulo)}</div><div class="det-tl-v">{valor}</div></div></div>')


@_dialogo_detalhes
def detalhes_at(rota):
    ind = calcular_indicadores_rota(rota)
    classe_status = {"Em rota": "chip-info", "Concluída": "chip-ok"}.get(ind["status"], "chip-warn")
    janela = _escapar_html(str(rota.get("Janela", "-")))

    st.markdown(
        f'<div class="det-head"><div><div class="det-at">{_escapar_html(rota["AT"])}</div>'
        f'<div class="det-driver">{_escapar_html(rota["Motorista"] or "Sem motorista")} · Janela {janela}</div></div>'
        f'<span class="status {classe_status}">{ind["status"]}</span></div>',
        unsafe_allow_html=True,
    )

    if ind["alerta"]:
        texto = (f"Sem baixa há {formatar_duracao_curta(ind['min_sem_baixa'])} e ainda restam "
                 f"{ind['pendentes']} pendente(s). Vale contatar o motorista.")
        (st.error if ind["alerta"] == "critico" else st.warning)(texto)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Entregues", f"{ind['entregues']}/{ind['total']}")
    c2.metric("Pendentes", ind["pendentes"])
    c3.metric("On Hold", ind["onhold"])
    c4.metric("Performance", rota.get("Performance %", "0.0%"))
    st.markdown(render_barra_percentual(calcular_percentual_progresso(rota), f"Esperado: {_esperada(rota)}"), unsafe_allow_html=True)

    # ---- linha do tempo ----
    def _hm(dt):
        return dt.strftime("%H:%M") if dt else "-"

    itens = [
        _linha_tempo_item("Rota atribuída", _escapar_html(str(rota.get("Hora Atribuição", "-")))),
        _linha_tempo_item("Primeira baixa", _hm(ind["primeira_baixa"])),
    ]
    if ind["ultima_baixa"]:
        extra = f' <small>(há {formatar_duracao_curta(ind["min_sem_baixa"])})</small>' if ind["min_sem_baixa"] is not None else ""
        itens.append(_linha_tempo_item("Última baixa", f'{_hm(ind["ultima_baixa"])}{extra}',
                                       {"critico": "bad", "atencao": "warn"}.get(ind["alerta"], "ok")))
    else:
        itens.append(_linha_tempo_item("Última baixa", "-"))
    if ind["status"] == "Concluída":
        concluido = rota.get("Complete Time V2")
        itens.append(_linha_tempo_item("Rota concluída", _escapar_html(epoch_para_data(concluido)) if concluido else "Sim", "ok"))
    elif ind["previsao"]:
        itens.append(_linha_tempo_item("Previsão de conclusão", f'~{_hm(ind["previsao"])}', "info"))
    st.markdown("#### 🕒 Linha do tempo")
    st.markdown('<div class="det-timeline">' + "".join(itens) + "</div>", unsafe_allow_html=True)

    if ind["ritmo_hora"] is not None:
        st.caption(f"Ritmo médio: {ind['ritmo_hora']:.1f} entregas/hora desde que a rota foi bipada. "
                   "A previsão considera só os pendentes (On Hold fica de fora).")

    # ---- baixas por hora ----
    por_hora = rota.get("Baixas por Hora") or {}
    if por_hora:
        st.markdown("#### 📈 Baixas por hora")
        horas_com_baixa = sorted(int(h) for h in por_hora)
        maximo = max(por_hora.values()) or 1
        barras = ""
        for h in range(horas_com_baixa[0], horas_com_baixa[-1] + 1):  # inclui horas sem baixa (valor 0)
            qtd = por_hora.get(f"{h:02d}", 0)
            barras += (f'<div class="det-bar"><span class="det-bar-v">{qtd}</span>'
                       f'<div class="det-bar-fill {"vazia" if not qtd else ""}" style="height:{max(qtd / maximo * 100, 3):.0f}%"></div>'
                       f'<span class="det-bar-h">{h:02d}h</span></div>')
        st.markdown(f'<div class="det-bars">{barras}</div>', unsafe_allow_html=True)
    elif ind["entregues"] > 0 and not ind["ultima_baixa"] and ind["status"] != "Aguardando bipar":
        campos = rota.get("Campos Tempo Pacote") or []
        st.info("Ainda não há horário de baixa guardado para esta rota. Atualize o hub; se continuar assim, a API não devolve o horário nos pacotes. "
                + (f"Campos de horário que a API devolveu: {', '.join(campos)}." if campos else "A API não devolveu nenhum campo de horário nos pacotes."))

    # ---- dados da rota ----
    st.markdown("#### 🧭 Dados da rota")
    campos_rota = [
        ("Driver ID", rota.get("Driver ID")), ("Modal", rota.get("Modal")), ("Gaiola", rota.get("Gaiola")),
        ("Bairro", rota.get("Bairro")), ("Cluster", rota.get("Cluster")), ("Cidade", rota.get("Cidade")),
        ("Paradas", rota.get("Paradas")), ("Distância (km)", rota.get("Distância KM")),
        ("Telefone", rota.get("Telefone") or "Sem contato"),
    ]
    st.markdown('<div class="det-grid">' + "".join(
        f'<div class="det-cell"><span>{_escapar_html(k)}</span><b>{_escapar_html(str(v if v not in (None, "") else "-"))}</b></div>'
        for k, v in campos_rota) + "</div>", unsafe_allow_html=True)

    if rota.get("Campo Horário Baixa"):
        st.caption(f"Horário da baixa lido do campo `{rota['Campo Horário Baixa']}` da API.")

    link_wpp = montar_link_whatsapp(st.session_state.get("hub", "LPE-12"), rota)
    if link_wpp:
        st.markdown(f'<a class="wpp-button" href="{link_wpp}" target="_blank">WhatsApp</a>', unsafe_allow_html=True)


def gerar_dataframe_ranking(rotas):
    linhas = []

    for rota in rotas:
        nome = str(rota.get("Motorista", "") or "").strip()
        if not nome or nome.upper() in ["NÃO BIPADA", "NAO BIPADA", "SEM MOTORISTA"]:
            continue

        try:
            total = int(rota.get("Total") or 0)
        except Exception:
            total = 0
        try:
            entregues = int(rota.get("Entregues") or 0)
        except Exception:
            entregues = 0
        try:
            pendentes = int(rota.get("Pendentes") or 0)
        except Exception:
            pendentes = 0
        try:
            on_hold = int(rota.get("On Hold") or 0)
        except Exception:
            on_hold = 0

        if total <= 0:
            continue

        performance = min(max((entregues / total) * 100, 0), 100)
        janela = str(rota.get("Janela", "") or "").strip().upper()
        if janela not in ["AM", "PM"]:
            janela = "Não definida"

        link_whatsapp = montar_link_whatsapp(
            st.session_state.get("hub", "LPE-12"),
            rota
        )

        linhas.append({
            "Motorista": nome.title(),
            "Performance": round(performance, 1),
            "Total": total,
            "Entregues": entregues,
            "Pendentes": pendentes,
            "On Hold": on_hold,
            "AT": str(rota.get("AT", "") or ""),
            "Janela": janela,
            "Gaiola": str(rota.get("Gaiola", "") or ""),
            "Cluster": str(rota.get("Cluster", "") or ""),
            "Modalidade": str(rota.get("Modalidade", "") or ""),
            "WhatsApp": link_whatsapp,
        })

    if pd is None:
        return []

    df = pd.DataFrame(linhas)

    if df.empty:
        return df

    return df.sort_values(
        by=["Performance", "Entregues", "Pendentes"],
        ascending=[False, False, True]
    )


def gerar_csv_ranking(rotas):
    df = gerar_dataframe_ranking(rotas)

    if pd is None or df.empty:
        return None

    return df.to_csv(index=False, sep=";", encoding="utf-8-sig")






def render_ranking_hub(hub):
    rotas = st.session_state.rotas_por_hub.get(hub, [])

    html(f'<div class="section-title">🏆 Ranking Operacional - {hub}</div>')
    st.caption("Classificação dos motoristas por performance, volume entregue e quantidade de pendentes.")

    if not rotas:
        st.info("Nenhuma rota carregada para gerar ranking.")
        return

    if pd is None:
        st.error("Para usar o ranking, instale pandas.")
        return

    df = gerar_dataframe_ranking(rotas)

    if df.empty:
        st.info("Nenhum motorista com dados válidos para ranking.")
        return

    # =========================
    # FILTROS E LIMITES
    # =========================
    f1, f2, f3 = st.columns([1.1, 1, 1])
    with f1:
        filtro_janela = st.selectbox(
            "Janela",
            ["Consolidado", "AM", "PM"],
            key=f"ranking_janela_{hub}"
        )
    with f2:
        minimo_destaque = st.number_input(
            "Destaques a partir de (%)",
            min_value=0.0,
            max_value=100.0,
            value=97.0,
            step=1.0,
            key=f"ranking_min_{hub}"
        )
    with f3:
        limite_ofensor = st.number_input(
            "Ofensor abaixo de (%)",
            min_value=0.0,
            max_value=100.0,
            value=90.0,
            step=1.0,
            key=f"ranking_ofensor_{hub}"
        )

    busca_motorista = st.text_input(
        "Buscar motorista",
        placeholder="Digite parte do nome do motorista",
        key=f"ranking_busca_{hub}"
    )

    df_filtrado = df.copy()
    if filtro_janela in ["AM", "PM"]:
        df_filtrado = df_filtrado[df_filtrado["Janela"] == filtro_janela]

    if busca_motorista.strip():
        df_filtrado = df_filtrado[
            df_filtrado["Motorista"].str.contains(
                busca_motorista.strip(),
                case=False,
                na=False
            )
        ]

    if df_filtrado.empty:
        st.warning("Nenhum motorista encontrado com os filtros selecionados.")
        return

    # =========================
    # CLASSIFICAÇÃO
    # =========================
    def classificar(performance):
        if performance >= minimo_destaque:
            return "🟢 Destaque"
        if performance < limite_ofensor:
            return "🔴 Ofensor"
        return "🟡 Atenção"

    df_filtrado["Classificação"] = df_filtrado["Performance"].apply(classificar)
    df_filtrado = df_filtrado.sort_values(
        ["Performance", "Entregues", "Pendentes"],
        ascending=[False, False, True]
    ).reset_index(drop=True)
    df_filtrado.insert(0, "Posição", range(1, len(df_filtrado) + 1))

    destaques = df_filtrado[df_filtrado["Classificação"] == "🟢 Destaque"]
    atencao = df_filtrado[df_filtrado["Classificação"] == "🟡 Atenção"]
    ofensores = df_filtrado[df_filtrado["Classificação"] == "🔴 Ofensor"]

    # =========================
    # RESUMO EXECUTIVO
    # =========================
    motoristas_avaliados = len(df_filtrado)
    performance_media = float(df_filtrado["Performance"].mean()) if motoristas_avaliados else 0
    melhor_performance = float(df_filtrado["Performance"].max()) if motoristas_avaliados else 0
    pendentes_ofensores = int(ofensores["Pendentes"].sum()) if not ofensores.empty else 0

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("Motoristas", motoristas_avaliados)
    c2.metric("Performance média", f"{performance_media:.1f}%")
    c3.metric("🟢 Destaques", len(destaques))
    c4.metric("🟡 Atenção", len(atencao))
    c5.metric("🔴 Ofensores", len(ofensores))
    c6.metric("Pendentes ofensores", f"{pendentes_ofensores:,}".replace(",", "."))

    st.caption(f"Melhor performance no filtro atual: **{melhor_performance:.1f}%**")

    # =========================
    # EXPORTAÇÃO
    # =========================
    exportar = df_filtrado.drop(columns=["WhatsApp"], errors="ignore")
    st.download_button(
        label=f"📥 Exportar ranking filtrado - {hub}",
        data=exportar.to_csv(index=False, sep=";", encoding="utf-8-sig"),
        file_name=f"ranking_operacional_{hub}_{agora_brasil().strftime('%d_%m_%Y')}.csv",
        mime="text/csv",
        key=f"baixar_ranking_csv_{hub}",
        type="primary"
    )

    # =========================
    # PÓDIO
    # =========================
    html('<div class="section-title">🥇 Pódio do Dia</div>')
    top3 = df_filtrado.head(3)
    if top3.empty:
        st.info("Sem dados para montar o pódio.")
    else:
        podium_cols = st.columns(3)
        medalhas = ["🥇", "🥈", "🥉"]
        for idx, (_, row) in enumerate(top3.iterrows()):
            with podium_cols[idx]:
                with st.container(border=True):
                    st.markdown(f"### {medalhas[idx]} {row['Motorista']}")
                    st.metric("Performance", f"{row['Performance']:.1f}%")
                    st.caption(
                        f"AT: {row['AT']} | Entregues: {int(row['Entregues'])} | "
                        f"Pendentes: {int(row['Pendentes'])} | {row['Janela']}"
                    )

    # =========================
    # TABELAS POR FAIXA
    # =========================
    aba_geral, aba_destaques, aba_atencao, aba_ofensores = st.tabs([
        "📋 Ranking completo",
        "🟢 Destaques",
        "🟡 Atenção",
        "🔴 Ofensores"
    ])

    colunas_exibicao = [
        "Posição", "Classificação", "Motorista", "AT", "Janela",
        "Total", "Entregues", "Pendentes", "On Hold",
        "Performance", "Gaiola", "Cluster", "WhatsApp"
    ]
    colunas_exibicao = [c for c in colunas_exibicao if c in df_filtrado.columns]

    def mostrar_tabela(base, mensagem_vazia):
        if base.empty:
            st.info(mensagem_vazia)
            return

        tabela = base[colunas_exibicao].copy()
        st.dataframe(
            tabela,
            use_container_width=True,
            hide_index=True,
            column_config={
                "Posição": st.column_config.NumberColumn("Posição", format="%d"),
                "Performance": st.column_config.ProgressColumn(
                    "Performance",
                    min_value=0,
                    max_value=100,
                    format="%.1f%%"
                ),
                "WhatsApp": st.column_config.LinkColumn(
                    "Contato",
                    display_text="Abrir WhatsApp"
                ),
            }
        )

    with aba_geral:
        mostrar_tabela(df_filtrado, "Nenhum motorista encontrado.")

    with aba_destaques:
        mostrar_tabela(destaques, "Nenhum motorista na faixa de Destaque.")

    with aba_atencao:
        mostrar_tabela(atencao, "Nenhum motorista na faixa de Atenção.")

    with aba_ofensores:
        mostrar_tabela(ofensores, "Nenhum ofensor no filtro atual.")
        if not ofensores.empty:
            total_rotas_ofensoras = len(ofensores)
            media_ofensores = float(ofensores["Performance"].mean())
            st.warning(
                f"Foram identificadas **{total_rotas_ofensoras} rotas ofensoras**, "
                f"com performance média de **{media_ofensores:.1f}%** e "
                f"**{pendentes_ofensores} pacotes pendentes**."
            )

def render_header(titulo="Dashboard de Hubs", subtitulo="Acompanhe a performance operacional dos hubs em tempo real."):
    c1, c2, c3 = st.columns([0.7, 5, 2])
    with c1:
        html('<div class="hub-icon header-hub-icon">🏢</div>')
    with c2:
        html(f'<div class="title">{titulo}</div><div class="subtitle">{subtitulo}</div>')
    with c3:
        if LOGO_PATH.exists():
            st.image(str(LOGO_PATH), width=220)
        else:
            html("<h2 style='color:#ee4d2d;text-align:right;'>🛍️ Shopee</h2>")


def voltar_home_botao():
    st.session_state.tela = "home"
    st.query_params["auth"] = st.session_state.get("auth_token", "")
    st.query_params["u"] = st.session_state.get("usuario_login", "")
    st.query_params["tela"] = "home"
    st.query_params["theme"] = "dark" if st.session_state.get("tema_escuro", False) else "light"
    if "hub" in st.query_params:
        del st.query_params["hub"]
    st.rerun()


def render_home():
    render_header()
    mostrar_alerta_persistencia()
    html('<div class="section-title">Selecione um Hub</div>')
    for hub_nome in hubs_visiveis_usuario():
        dados = st.session_state.hubs[hub_nome]
        ultima_atualizacao_hub = dados.get("Última Atualização", "Sem atualização")
        rotas_faltando_carregar = int(dados.get("Não Coletadas", 0) or 0)
        html(f"""
        <div class="hub-list-card"><div><div class="hub-list-name">{hub_nome}</div><div class="hub-list-icon">🏢</div></div>
        <div><div class="hub-metric-label">📦 Volume</div><div class="hub-metric-value">{dados['Volume']:,}</div><div class="hub-metric-sub">pacotes</div></div>
        <div><div class="hub-metric-label">🔗 Rotas</div><div class="hub-metric-value">{dados['Total de Rotas']:,}</div><div class="hub-metric-sub">rotas</div></div>
        <div><div class="hub-metric-label">✅ Entregues</div><div class="hub-metric-value">{dados['Entregues']:,}</div><div class="hub-metric-sub">pacotes</div></div>
        <div><div class="hub-metric-label">⏸️ On Hold</div><div class="hub-metric-value">{dados['Onhold']:,}</div><div class="hub-metric-sub">pacotes</div></div>
        <div><div class="status-list">Ativo</div><div class="hub-card-extra-info"><div class="hub-card-info-line">🕘 Atualizado: <strong>{ultima_atualizacao_hub}</strong></div><div class="hub-card-info-line hub-card-info-warning">🚚 Faltam carregar: <strong>{rotas_faltando_carregar}</strong> rotas</div></div><div class="open-hover" style="margin-top:14px;"><a class="hub-open-btn" href="?{auth_query(f'tela=hub&hub={hub_nome}&theme={tema_atual_url}')}" target="_self">Abrir Dashboard →</a></div></div></div>
        """.replace(",", "."))
    html(f'<div class="last-update-home">🕘 Última atualização: {agora_brasil().strftime("%d/%m/%Y %H:%M")}</div>')


def render_dashboard_hub(hub):
    dados = st.session_state.hubs[hub]
    rotas_hub = st.session_state.rotas_por_hub.get(hub, [])
    ultima_atualizacao_hub = dados.get("Última Atualização", "Sem atualização")
    if st.button("← Voltar para Hubs", key=f"voltar_{hub}", type="primary"):
        voltar_home_botao()
    html(f'<div class="dashboard-box"><div style="display:flex;justify-content:space-between;align-items:center;"><div><span class="dashboard-hub">{hub}</span><span class="status" style="float:none;margin-left:18px;">Ativo</span></div><div class="last-update">Última atualização: {ultima_atualizacao_hub} 🔄</div></div></div>')
    render_painel_saude_sistema(hub)
    volume = dados["Volume"]
    entregues = dados["Entregues"]
    pendentes = dados["Pendentes"]
    performance = entregues / volume if volume else 0
    falta = entregues / volume if volume else 0
    meta_95 = math.ceil(volume * 0.95) if volume else 0
    faltam_meta = max(meta_95 - entregues, 0)
    progresso_meta = entregues / meta_95 if meta_95 else 0
    cor_perf = "green-bar" if performance >= 0.95 else "red"

    metricas_1 = [("📦", "Volume", dados["Volume"], "orange"), ("✅", "Entregues", dados["Entregues"], "green"), ("⏱️", "Pendentes", dados["Pendentes"], "yellow"), ("🚚", "Pacotes em Rota de Entrega", dados["Pacotes em Rota de Entrega"], "purple")]
    for col, (icone, nome, valor, cor) in zip(st.columns(4), metricas_1):
        with col:
            html(f'<div class="metric"><div class="circle {cor}">{icone}</div><div><div class="metric-title">{nome}</div><div class="metric-value">{valor:,}</div></div></div>'.replace(",", "."))
    metricas_2 = [("⏸️", "Onhold", dados["Onhold"], "blue"), ("🔗", "Total de Rotas", dados["Total de Rotas"], "blue"), ("📦", "Não Coletadas", dados["Não Coletadas"], "orange")]
    for col, (icone, nome, valor, cor) in zip(st.columns(3), metricas_2):
        with col:
            html(f'<div class="metric second"><div class="circle {cor}">{icone}</div><div><div class="metric-title">{nome}</div><div class="metric-value">{valor:,}</div></div></div>'.replace(",", "."))
    p1, p2, p3 = st.columns(3)
    with p1:
        html(f'<div class="progress-card"><div class="progress-title">Performance atual</div><div class="progress-bg"><div class="fill {cor_perf}" style="width:{performance*100:.1f}%;"></div></div><div class="progress-info"><span>{entregues:,} / {volume:,} entregues</span><b style="color:#ef233c;">{performance*100:.1f}%</b></div></div>'.replace(",", "."))
    with p2:
        html(f'<div class="progress-card"><div class="progress-title">Meta 95%</div><div class="progress-bg"><div class="fill orange-bar" style="width:{min(progresso_meta,1)*100:.1f}%;"></div></div><div class="progress-info"><span>Meta: {meta_95:,} entregas</span><b>Faltam {faltam_meta:,}</b></div></div>'.replace(",", "."))
    with p3:
        html(f'<div class="progress-card"><div class="progress-title">Falta para concluir 100%</div><div class="progress-bg"><div class="fill blue-bar" style="width:{falta*100:.1f}%;"></div></div><div class="progress-info"><span>Faltam {pendentes:,}</span><b style="color:#0066ff;">{falta*100:.1f}%</b></div></div>'.replace(",", "."))

    def render_card_janela(nome_janela, icone, cor_barra):
        volume_j = int(dados.get(f"Volume {nome_janela}", 0) or 0)
        entregues_j = int(dados.get(f"Entregues {nome_janela}", 0) or 0)
        pendentes_j = int(dados.get(f"Pendentes {nome_janela}", 0) or 0)
        onhold_j = int(dados.get(f"Onhold {nome_janela}", 0) or 0)
        rotas_j = int(dados.get(f"Rotas {nome_janela}", 0) or 0)
        perf_j = entregues_j / volume_j if volume_j else 0
        html(f'''
        <div class="progress-card">
            <div class="progress-title">{icone} Janela {nome_janela}</div>
            <div class="progress-bg"><div class="fill {cor_barra}" style="width:{perf_j*100:.1f}%;"></div></div>
            <div class="progress-info"><span>Performance</span><b>{perf_j*100:.1f}%</b></div>
            <div class="progress-info"><span>Volume</span><b>{volume_j:,}</b></div>
            <div class="progress-info"><span>Entregues</span><b>{entregues_j:,}</b></div>
            <div class="progress-info"><span>Pendentes</span><b>{pendentes_j:,}</b></div>
            <div class="progress-info"><span>On Hold</span><b>{onhold_j:,}</b></div>
            <div class="progress-info"><span>Rotas</span><b>{rotas_j:,}</b></div>
        </div>
        '''.replace(",", "."))

    html('<div class="section-title">Performance por Janela</div>')
    janela_col1, janela_col2 = st.columns(2)
    with janela_col1:
        render_card_janela("AM", "🌅", "orange-bar")
    with janela_col2:
        render_card_janela("PM", "🌆", "blue-bar")

    if rotas_hub:
        linhas_csv = []
        for rota in rotas_hub:
            linhas_csv.append({
                "Hub": hub,
                "AT": rota.get("AT", ""),
                "Janela": rota.get("Janela", "-"),
                "Driver ID": rota.get("Driver ID", ""),
                "Motorista": rota.get("Motorista", ""),
                "Telefone": rota.get("Telefone", ""),
                "Modal": rota.get("Modal", ""),
                "Gaiola": rota.get("Gaiola", ""),
                "Bairro": rota.get("Bairro", ""),
                "Cluster": rota.get("Cluster", ""),
                "Hora Bipada": rota.get("Hora Bipada", ""),
                "Hora Atribuição": rota.get("Hora Atribuição", ""),
                "Cidade": rota.get("Cidade", ""),
                "Station": rota.get("Station", ""),
                "Total": rota.get("Total", 0),
                "Entregues": rota.get("Entregues", 0),
                "Pendentes": rota.get("Pendentes", 0),
                "On Hold": rota.get("On Hold", 0),
                "Performance": rota.get("Performance %", "0.0%"),
            })

        output = StringIO()
        writer = csv.DictWriter(output, fieldnames=list(linhas_csv[0].keys()), delimiter=";")
        writer.writeheader()
        writer.writerows(linhas_csv)

        st.download_button(
            label=f"📥 Exportar CSV - {hub}",
            data="\ufeff" + output.getvalue(),
            file_name=f"{hub}_motoristas_{agora_brasil().strftime('%d-%m-%Y_%H-%M')}.csv",
            mime="text/csv",
            key=f"exportar_csv_{hub}",
            type="primary",
            use_container_width=True
        )

    if rotas_hub:
        html('<div class="section-title">Lista de ATs do Hub</div>')
        col_ord1, col_ord2 = st.columns([2, 1])
        with col_ord1:
            campo_ordenacao = st.selectbox("Ordenar por", ["Progresso", "Taxa esperada", "Hora Bipada", "Última baixa", "Motorista", "Janela", "AT", "Total", "Entregues", "Pendentes"], index=0, key=f"ordenar_{hub}")
        with col_ord2:
            ordem_desc = st.toggle("Decrescente", value=True, key=f"ordem_{hub}")
        rotas_exibicao = ordenar_rotas(rotas_hub, campo_ordenacao, ordem_desc)
        COLUNAS_ATS = [1.9, 0.9, 3.0, 1.7, 1.8, 2.7, 2.3, 1.4, 1.5]
        for col, titulo in zip(st.columns(COLUNAS_ATS), ["AT", "Janela", "Motorista", "Hora bipada", "Última baixa", "Progresso", "Taxa esperada", "Ação", "WhatsApp"]):
            with col:
                html(f'<div class="ats-header-cell center">{titulo}</div>')
        for i, rota in enumerate(rotas_exibicao):
            c_at, c_janela, c_motorista, c_hora, c_baixa, c_prog, c_esperada, c_btn, c_wpp = st.columns(COLUNAS_ATS)
            progresso_percentual = calcular_percentual_progresso(rota)
            taxa_esperada = calcular_taxa_esperada_entrega(rota)
            progresso_texto = f'{int(rota.get("Entregues") or 0)}/{int(rota.get("Total") or 0)}'
            with c_at: html(f'<div class="ats-cell at-code">{rota["AT"]}</div>')
            with c_janela: html(f'<div class="ats-cell center">{rota.get("Janela", "-")}</div>')
            with c_motorista: html(f'<div class="ats-cell">{rota["Motorista"] or "Sem motorista"}</div>')
            with c_hora: html(f'<div class="ats-cell hora">{formatar_hora_curta(rota["Hora Bipada"])}</div>')
            with c_baixa:
                ind_linha = calcular_indicadores_rota(rota)
                if ind_linha["ultima_baixa"]:
                    classe_baixa = {"critico": "bad", "atencao": "warn"}.get(ind_linha["alerta"], "")
                    sufixo = f'<small>{formatar_duracao_compacta(ind_linha["min_sem_baixa"])}</small>' if ind_linha["min_sem_baixa"] is not None else ""
                    html(f'<div class="ats-cell baixa {classe_baixa}">{ind_linha["ultima_baixa"].strftime("%H:%M")}{sufixo}</div>')
                else:
                    html('<div class="ats-cell baixa"><span class="expected-empty">-</span></div>')
            with c_prog: html(f'<div class="ats-cell">{render_barra_percentual(progresso_percentual, progresso_texto)}</div>')
            with c_esperada:
                html('<div class="ats-cell"><span class="expected-empty">-</span></div>' if taxa_esperada is None else f'<div class="ats-cell expected-progress">{render_barra_percentual(taxa_esperada, "8h")}</div>')
            with c_btn:
                if st.button("Abrir", key=f"detalhe_{hub}_{i}_{rota['AT']}", use_container_width=True, type="primary"):
                    detalhes_at(rota)
            with c_wpp:
                link_wpp = montar_link_whatsapp(hub, rota)
                st.markdown(f'<a class="wpp-button" href="{link_wpp}" target="_blank">WhatsApp</a>' if link_wpp else '<span class="sem-contato">Sem contato</span>', unsafe_allow_html=True)
    else:
        st.info(f"Nenhuma rota carregada para {hub}. Abra a aba Configuração e atualize este hub.")
















def _parse_iso_brasil(valor):
    try:
        if not valor:
            return None
        dt = datetime.fromisoformat(str(valor))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=FUSO_BRASIL)
        return dt.astimezone(FUSO_BRASIL)
    except Exception:
        return None


def _formatar_duracao(segundos):
    try:
        segundos = max(float(segundos or 0), 0)
    except Exception:
        segundos = 0
    minutos = int(segundos // 60)
    resto = int(segundos % 60)
    return f"{minutos}m {resto:02d}s" if minutos else f"{resto}s"


def _registrar_execucao_atualizacao(hub, tipo, status, duracao, erro=""):
    cfg = st.session_state.config_por_hub.get(hub, config_default()).copy()
    agora = agora_brasil()
    item = {
        "horario": agora.isoformat(),
        "tipo": tipo,
        "status": status,
        "duracao": round(float(duracao or 0), 2),
        "erro": str(erro or "")[:400],
    }
    historico = list(cfg.get("auto_history", []) or [])
    historico.insert(0, item)
    cfg["auto_history"] = historico[:20]
    cfg["auto_last_attempt"] = item["horario"]
    cfg["auto_last_status"] = status
    cfg["auto_last_error"] = item["erro"]
    cfg["auto_last_duration"] = item["duracao"]
    cfg["auto_last_type"] = tipo
    st.session_state.config_por_hub[hub] = cfg


def _agendar_proxima_atualizacao(hub, minutos=None, base=None):
    cfg = st.session_state.config_por_hub.get(hub, config_default()).copy()
    intervalo = int(minutos or cfg.get("auto_update_minutes", 60) or 60)
    referencia = base or agora_brasil()
    cfg["auto_next_at"] = (referencia + timedelta(minutes=intervalo)).isoformat()
    st.session_state.config_por_hub[hub] = cfg
    return cfg["auto_next_at"]



def _texto_config_valido(valor):
    return bool(str(valor or "").strip())


def _mesclar_config_sem_apagar(base, complemento):
    """
    Mescla configurações sem substituir Bash/ATs válidos por campos vazios de outra sessão.
    """
    resultado = config_default()
    if isinstance(base, dict):
        resultado.update(base)

    if not isinstance(complemento, dict):
        return resultado

    campos_texto = ["bash_list", "bash_v2", "ats", "ats_am", "ats_pm"]
    for campo in campos_texto:
        valor = complemento.get(campo)
        if _texto_config_valido(valor):
            resultado[campo] = valor

    for campo in [
        "auto_update_enabled",
        "auto_update_minutes",
        "auto_next_at",
        "auto_last_attempt",
        "auto_last_status",
        "auto_last_error",
        "auto_last_duration",
        "auto_last_type",
        "auto_history",
    ]:
        if campo in complemento and complemento.get(campo) is not None:
            resultado[campo] = complemento.get(campo)

    resultado["db_link"] = ""
    return resultado


def carregar_config_execucao_hub(hub, usar_widgets=False):
    """
    Fonte única de configuração para atualização.

    Ordem:
    1. configuração existente na sessão;
    2. campos visíveis da Configuração, somente na atualização manual;
    3. Supabase, caso Bash LIST/V2 ou ATs estejam ausentes/inválidos.

    O merge nunca troca um Bash válido por texto vazio de outra sessão.
    """
    cfg = _mesclar_config_sem_apagar(
        config_default(),
        st.session_state.config_por_hub.get(hub, {})
    )

    if usar_widgets:
        cfg_widgets = {
            "bash_list": st.session_state.get(f"bash_list_{hub}", ""),
            "bash_v2": st.session_state.get(f"bash_v2_{hub}", ""),
            "ats_am": st.session_state.get(f"ats_am_{hub}", ""),
            "ats_pm": st.session_state.get(f"ats_pm_{hub}", ""),
        }
        cfg_widgets["ats"] = "\n".join([
            str(cfg_widgets.get("ats_am", "") or ""),
            str(cfg_widgets.get("ats_pm", "") or ""),
        ]).strip()
        cfg = _mesclar_config_sem_apagar(cfg, cfg_widgets)

    def configuracao_incompleta(config):
        ats_ok = bool(
            limpar_ats(str(config.get("ats_am", "") or ""))
            or limpar_ats(str(config.get("ats_pm", "") or ""))
            or limpar_ats(str(config.get("ats", "") or ""))
        )
        return not (
            _texto_config_valido(config.get("bash_list"))
            and _texto_config_valido(config.get("bash_v2"))
            and ats_ok
        )

    # Busca diretamente no Supabase quando a sessão do usuário não tem tudo.
    if configuracao_incompleta(cfg):
        try:
            sb = get_supabase()
            if sb:
                resposta = (
                    sb.table(SUPABASE_TABLE_HUBS)
                    .select("dados")
                    .eq("hub", hub)
                    .limit(1)
                    .execute()
                )
                for item in resposta.data or []:
                    dados = item.get("dados", {})
                    cfg_nuvem = dados.get("__config", {}) if isinstance(dados, dict) else {}
                    cfg = _mesclar_config_sem_apagar(cfg, cfg_nuvem)
                    break
        except Exception as e:
            registrar_aviso("Configuração", f"Não consegui recuperar a configuração salva: {e}", hub=hub, nivel="aviso", dica="A atualização pode usar um Bash/ATs desatualizados.")

    # Normaliza ATS legado.
    if not _texto_config_valido(cfg.get("ats_am")) and _texto_config_valido(cfg.get("ats")):
        cfg["ats_am"] = cfg.get("ats", "")
    cfg["ats"] = "\n".join([
        str(cfg.get("ats_am", "") or ""),
        str(cfg.get("ats_pm", "") or ""),
    ]).strip()

    st.session_state.config_por_hub[hub] = cfg
    return cfg


def validar_config_execucao_hub(cfg):
    bash_list = str(cfg.get("bash_list", "") or "").strip()
    bash_v2 = str(cfg.get("bash_v2", "") or "").strip()

    if not bash_list:
        raise ValueError("Bash LIST/AUTH não configurado para este hub.")
    if not bash_v2:
        raise ValueError("Bash V2 não configurado para este hub.")

    # JSON é aceito; cURL precisa possuir URL.
    if not bash_list.startswith("{"):
        url_list, _, _ = parse_curl(bash_list)
        if not url_list:
            raise ValueError(
                "O Bash LIST/AUTH salvo não contém uma URL válida. "
                "Cole novamente o cURL completo e salve as configurações."
            )

    if not bash_v2.startswith("{"):
        url_v2, _, _ = parse_curl(bash_v2)
        if not url_v2:
            raise ValueError(
                "O Bash V2 salvo não contém uma URL válida. "
                "Recarregue as configurações ou cole novamente o cURL completo do V2."
            )

    ats_am = limpar_ats(str(cfg.get("ats_am", cfg.get("ats", "")) or ""))
    ats_pm = limpar_ats(str(cfg.get("ats_pm", "") or ""))
    if not ats_am and not ats_pm:
        raise ValueError("Nenhuma AT AM ou PM configurada para este hub.")

    return bash_list, bash_v2, ats_am, ats_pm

def executar_atualizacao_hub(
    hub,
    tipo="Manual",
    somente_v2=True,
    arquivo_database=None,
    exibir_mensagens=True,
):
    """Executa a mesma atualização do botão manual, podendo ser chamada automaticamente."""
    chave_execucao = f"atualizacao_em_andamento_{hub}"
    if st.session_state.get(chave_execucao, False):
        if exibir_mensagens:
            st.warning("⚠️ Já existe uma atualização em andamento para este hub.")
        return False

    # Atualização manual usa os campos visíveis; automática usa a configuração salva.
    cfg = carregar_config_execucao_hub(
        hub,
        usar_widgets=(str(tipo).lower() == "manual")
    )
    bash_list, bash_v2, ats_am, ats_pm = validar_config_execucao_hub(cfg)

    inicio = time.time()
    st.session_state[chave_execucao] = True
    st.session_state[f"etapa_atualizacao_{hub}"] = "Preparando atualização"

    barra = st.progress(0) if exibir_mensagens else None
    status_box = st.empty() if exibir_mensagens else None

    def etapa(percentual, mensagem):
        st.session_state[f"etapa_atualizacao_{hub}"] = mensagem
        if barra is not None:
            barra.progress(min(max(int(percentual), 0), 100))
        if status_box is not None:
            status_box.info(mensagem)

    try:
        st.session_state.terminal = []
        etapa(5, f"🔄 {tipo}: preparando dados do {hub}")

        ats = list(dict.fromkeys(ats_am + ats_pm))
        if not ats:
            raise ValueError("Nenhuma AT AM ou PM configurada.")

        mapa_janelas = {at: "AM" for at in ats_am}
        mapa_janelas.update({at: "PM" for at in ats_pm})
        contatos_database = st.session_state.contatos_por_hub.get(hub, {}) or {}

        if arquivo_database is not None:
            etapa(12, "📂 Carregando Database de contatos")
            contatos_database = carregar_database_arquivo(arquivo_database)
            st.session_state.contatos_por_hub[hub] = contatos_database

        etapa(20, "🔐 Validando LIST/AUTH")
        try:
            carregar_json_ou_curl(bash_list)
        except Exception as e:
            log(f"LIST/AUTH não validado previamente; tentativa continuará: {e}")

        etapa(32, "🚚 Consultando rotas no V2")
        lista_v2 = (
            buscar_todas_paginas_v2(bash_v2)
            if somente_v2
            else carregar_json_ou_curl(bash_v2).get("data", {}).get("list", [])
        )

        etapa(48, "🧩 Cruzando ATs AM/PM com o V2")
        mapa_v2 = processar_rotas_v2(lista_v2, ats, mapa_janelas=mapa_janelas)
        if not mapa_v2:
            raise ValueError("Nenhuma AT configurada foi encontrada no V2.")

        etapa(58, "📦 Consultando pacotes por AT")
        metricas_lote = buscar_metricas_em_lote(
            bash_list,
            mapa_v2,
            max_workers=6
        )

        etapa(76, "📊 Calculando métricas operacionais")
        for at, metricas in metricas_lote.items():
            rota = mapa_v2[at]
            for _campo_baixa, _padrao in (("Primeira Baixa", 0), ("Última Baixa", 0), ("Baixas por Hora", {}),
                                          ("Campo Horário Baixa", ""), ("Campos Tempo Pacote", [])):
                rota[_campo_baixa] = metricas.get(_campo_baixa, _padrao)

            if bool(rota.get("Rota Concluida V2", False)):
                try:
                    total_v2 = int(rota.get("Total V2") or 0)
                except Exception:
                    total_v2 = 0

                total_final = total_v2 if total_v2 > 0 else int(metricas.get("Total") or 0)
                rota["Total"] = total_final
                rota["Entregues"] = total_final
                rota["On Hold"] = 0
                rota["Pendentes"] = 0
                rota["Performance"] = 1 if total_final else 0
                rota["Performance %"] = "100.0%" if total_final else "0.0%"
            else:
                rota["Total"] = metricas["Total"]
                rota["Entregues"] = metricas["Entregues"]
                rota["On Hold"] = metricas["On Hold"]
                rota["Pendentes"] = metricas["Pendentes"]
                rota["Performance"] = metricas["Performance"]
                rota["Performance %"] = metricas["Performance %"]

        etapa(86, "🏆 Atualizando Dashboard, Ranking e Inteligência")
        rotas = criar_rotas_apenas_v2(mapa_v2)
        rotas = aplicar_contatos_nas_rotas(rotas, contatos_database)
        st.session_state.rotas_por_hub[hub] = rotas
        atualizar_hub_com_rotas(hub, rotas)
        salvar_historico_driver_supabase(hub, rotas, limite_ofensor=95.0)

        etapa(94, "☁️ Salvando dados no Supabase")
        duracao = time.time() - inicio
        _registrar_execucao_atualizacao(hub, tipo, "Sucesso", duracao)
        cfg_final = st.session_state.config_por_hub.get(hub, config_default()).copy()
        if cfg_final.get("auto_update_enabled", False):
            _agendar_proxima_atualizacao(
                hub,
                minutos=cfg_final.get("auto_update_minutes", 60),
                base=agora_brasil()
            )
        salvar_estado_persistido(hub)

        etapa(100, f"✅ {tipo} concluída em {_formatar_duracao(duracao)}")
        if exibir_mensagens:
            st.success(f"Atualização do {hub} finalizada com sucesso.")
        return True

    except Exception as e:
        duracao = time.time() - inicio
        erro = str(e)
        _registrar_execucao_atualizacao(hub, tipo, "Falhou", duracao, erro)
        cfg_final = st.session_state.config_por_hub.get(hub, config_default()).copy()
        if cfg_final.get("auto_update_enabled", False):
            _agendar_proxima_atualizacao(
                hub,
                minutos=cfg_final.get("auto_update_minutes", 60),
                base=agora_brasil()
            )
        salvar_estado_persistido(hub)
        log(f"ERRO: {erro}")
        registrar_aviso("Atualização", f"A atualização ({tipo}) falhou: {erro}", hub=hub, nivel="erro")
        if status_box is not None:
            status_box.error(f"❌ Atualização falhou: {erro}")
        if exibir_mensagens:
            st.error(f"Erro ao processar: {erro}")
        return False

    finally:
        st.session_state[chave_execucao] = False


def render_status_atualizacao_automatica(hub, compacto=False):
    cfg = st.session_state.config_por_hub.get(hub, config_default())
    ativa = bool(cfg.get("auto_update_enabled", False))
    intervalo = int(cfg.get("auto_update_minutes", 60) or 60)
    proxima = _parse_iso_brasil(cfg.get("auto_next_at", ""))
    ultima = _parse_iso_brasil(cfg.get("auto_last_attempt", ""))
    status = str(cfg.get("auto_last_status", "") or "")
    erro = str(cfg.get("auto_last_error", "") or "")
    duracao = float(cfg.get("auto_last_duration", 0) or 0)
    tipo = str(cfg.get("auto_last_type", "") or "")

    agora = agora_brasil()
    if ativa and not proxima:
        _agendar_proxima_atualizacao(hub, intervalo, agora)
        proxima = _parse_iso_brasil(st.session_state.config_por_hub[hub].get("auto_next_at", ""))

    if ativa and proxima:
        restantes = max(int((proxima - agora).total_seconds()), 0)
        horas, resto = divmod(restantes, 3600)
        minutos, segundos = divmod(resto, 60)
        faltam = f"{horas:02d}:{minutos:02d}:{segundos:02d}"
        proxima_txt = proxima.strftime("%d/%m/%Y %H:%M")
    else:
        faltam = "--:--:--"
        proxima_txt = "Desativada"

    ultima_txt = ultima.strftime("%d/%m/%Y %H:%M:%S") if ultima else "Sem execução registrada"
    cor = "#22c55e" if status == "Sucesso" else ("#ef4444" if status == "Falhou" else "#f59e0b")
    icone = "🟢" if ativa else "⚪"

    classe = "auto-status"
    if ativa:
        classe += " ativa"
    if status == "Falhou":
        classe += " erro"
    if compacto:
        classe += " compacto"
    motivo_html = f'<div class="auto-status-motivo"><b>Motivo:</b> {_escapar_html(erro)}</div>' if erro else ""

    html(f"""
    <div class="{classe}">
      <div class="auto-status-grid">
        <div><b>{icone} Atualização automática: {'ATIVA' if ativa else 'DESATIVADA'}</b>
             <div class="auto-status-sub">Intervalo: {intervalo} minutos</div></div>
        <div><b>⏳ Próxima atualização</b>
             <div class="auto-status-big">{faltam}</div>
             <div class="auto-status-sub">{proxima_txt}</div></div>
        <div><b>Última execução</b>
             <div style="color:{cor};font-weight:900;">{status or 'Sem registro'}</div>
             <div class="auto-status-sub">{ultima_txt} · {tipo or '-'} · {_formatar_duracao(duracao)}</div></div>
      </div>
      {motivo_html}
    </div>
    """)


def render_painel_saude_sistema(hub, local="dash"):
    if not usuario_logado_eh_gestao():
        return

    cfg = st.session_state.config_por_hub.get(hub, config_default())
    historico = list(cfg.get("auto_history", []) or [])
    hoje = agora_brasil().date()
    historico_hoje = []
    for item in historico:
        dt = _parse_iso_brasil(item.get("horario", ""))
        if dt and dt.date() == hoje:
            historico_hoje.append(item)

    sucessos = sum(1 for i in historico_hoje if i.get("status") == "Sucesso")
    falhas = sum(1 for i in historico_hoje if i.get("status") == "Falhou")
    duracoes = [float(i.get("duracao", 0) or 0) for i in historico_hoje if i.get("status") == "Sucesso"]
    media = sum(duracoes) / len(duracoes) if duracoes else 0
    sb_ok = bool(get_supabase())
    list_ok = bool(str(cfg.get("bash_list", "") or "").strip())
    v2_ok = bool(str(cfg.get("bash_v2", "") or "").strip())

    with st.expander("🩺 Saúde do sistema — somente gestão", expanded=False):
        s1, s2, s3, s4, s5 = st.columns(5)
        s1.metric("Supabase", "🟢 Configurado" if sb_ok else "🔴 Indisponível")
        s2.metric("Bash LIST", "🟢 Configurado" if list_ok else "🔴 Ausente")
        s3.metric("Bash V2", "🟢 Configurado" if v2_ok else "🔴 Ausente")
        s4.metric("Execuções hoje", len(historico_hoje))
        s5.metric("Tempo médio", _formatar_duracao(media))

        st.caption(f"Sucessos hoje: **{sucessos}** · Falhas hoje: **{falhas}**")

        if historico:
            linhas = []
            for item in historico[:10]:
                dt = _parse_iso_brasil(item.get("horario", ""))
                linhas.append({
                    "Horário": dt.strftime("%d/%m/%Y %H:%M:%S") if dt else item.get("horario", ""),
                    "Tipo": item.get("tipo", ""),
                    "Resultado": "✅ Sucesso" if item.get("status") == "Sucesso" else "❌ Falhou",
                    "Tempo": _formatar_duracao(item.get("duracao", 0)),
                    "Motivo": item.get("erro", ""),
                })
            if pd is not None:
                st.dataframe(pd.DataFrame(linhas), use_container_width=True, hide_index=True)
            else:
                st.table(linhas)
        else:
            st.info("Ainda não há histórico de atualizações para este hub.")

        st.markdown("##### 🔎 Diagnóstico do horário de baixa")
        rotas_hub = st.session_state.get("rotas_por_hub", {}).get(hub, []) or []
        sem_horario = [r["AT"] for r in rotas_hub if int(r.get("Entregues") or 0) > 0 and not int(r.get("Última Baixa") or 0)]
        com_horario_ats = [r["AT"] for r in rotas_hub if int(r.get("Última Baixa") or 0)]
        st.caption(f"{len(com_horario_ats)} rota(s) com horário de baixa guardado e {len(sem_horario)} com entregas mas sem horário. "
                   "Se a atualização foi feita antes desta versão, rode **Atualizar** de novo antes de diagnosticar.")
        todas_ats = [r["AT"] for r in rotas_hub]
        padrao = (sem_horario[:3] + com_horario_ats[:2]) if rotas_hub else []
        escolhidas = st.multiselect("ATs para diagnosticar (até 12)", todas_ats, default=padrao, max_selections=12, key=f"diag_ats_{hub}_{local}")
        if st.button("Rodar diagnóstico", key=f"diag_btn_{hub}_{local}", disabled=not escolhidas or not list_ok):
            resultados, falhas = [], {}
            with st.spinner("Consultando os pacotes das ATs escolhidas..."):
                with ThreadPoolExecutor(max_workers=4) as executor:
                    futuros = {executor.submit(diagnosticar_pacotes_at, cfg.get("bash_list", ""), at): at for at in escolhidas}
                    for futuro in as_completed(futuros):
                        try:
                            resultados.append(futuro.result())
                        except Exception as e:
                            falhas[futuros[futuro]] = str(e)
            st.session_state[f"diag_res_{hub}"] = (sorted(resultados, key=lambda r: r["AT"]), falhas)
        if st.session_state.get(f"diag_res_{hub}"):
            resultados, falhas = st.session_state[f"diag_res_{hub}"]
            if resultados:
                if pd is not None:
                    st.dataframe(pd.DataFrame(resultados), use_container_width=True, hide_index=True)
                else:
                    st.table(resultados)
            for at, erro in falhas.items():
                st.error(f"{at}: {erro}")


def _executar_tick_automatico(hub):
    cfg = st.session_state.config_por_hub.get(hub, config_default())
    if not bool(cfg.get("auto_update_enabled", False)):
        return

    proxima = _parse_iso_brasil(cfg.get("auto_next_at", ""))
    if not proxima:
        _agendar_proxima_atualizacao(
            hub,
            minutos=cfg.get("auto_update_minutes", 60),
            base=agora_brasil()
        )
        salvar_estado_persistido(hub)
        return

    if agora_brasil() >= proxima:
        executar_atualizacao_hub(
            hub,
            tipo="Automática",
            somente_v2=True,
            arquivo_database=None,
            exibir_mensagens=False,
        )


if hasattr(st, "fragment"):
    @st.fragment(run_every=60)
    def render_motor_atualizacao_automatica(hub):
        _executar_tick_automatico(hub)
        render_status_atualizacao_automatica(hub, compacto=True)
else:
    def render_motor_atualizacao_automatica(hub):
        # Fallback para versões antigas do Streamlit:
        # verifica a agenda a cada interação da página.
        _executar_tick_automatico(hub)
        render_status_atualizacao_automatica(hub, compacto=True)


def salvar_preferencia_atualizacao_automatica(hub):
    """Persiste imediatamente ativação e intervalo da atualização automática."""
    try:
        mapa_intervalos = {
            "15 minutos": 15,
            "30 minutos": 30,
            "1 hora": 60,
            "2 horas": 120,
        }

        chave_ativa = f"auto_update_enabled_{hub}"
        chave_rotulo = f"auto_interval_label_{hub}"
        chave_minutos = f"auto_update_minutes_{hub}"

        ativa = bool(st.session_state.get(chave_ativa, False))
        rotulo = st.session_state.get(chave_rotulo, "1 hora")
        minutos = int(mapa_intervalos.get(rotulo, st.session_state.get(chave_minutos, 60)) or 60)

        cfg = st.session_state.config_por_hub.get(hub, config_default()).copy()
        estava_ativa = bool(cfg.get("auto_update_enabled", False))
        intervalo_anterior = int(cfg.get("auto_update_minutes", 60) or 60)

        cfg["auto_update_enabled"] = ativa
        cfg["auto_update_minutes"] = minutos
        st.session_state[chave_minutos] = minutos

        # Ao ativar ou trocar o intervalo, reinicia a contagem a partir de agora.
        if ativa:
            if (
                not estava_ativa
                or intervalo_anterior != minutos
                or not cfg.get("auto_next_at")
            ):
                cfg["auto_next_at"] = (
                    agora_brasil() + timedelta(minutes=minutos)
                ).isoformat()
        else:
            cfg["auto_next_at"] = ""

        st.session_state.config_por_hub[hub] = cfg

        # Salva imediatamente para não depender do botão geral de configurações.
        if salvar_estado_persistido(hub):
            st.session_state[f"auto_preferencia_salva_{hub}"] = agora_brasil().isoformat()
    except Exception as e:
        registrar_aviso("Atualização", f"Não consegui salvar a atualização automática: {e}", hub=hub, nivel="erro")

def render_configuracao_hub(hub):
    html(f'<div class="config-title">⚙️ Configuração Operacional - {hub}</div><div class="config-subtitle">Cole o Bash LIST, o Bash V2, informe as ATs e anexe a Database deste hub.</div>')

    if st.button(f"🔄 Recarregar configurações salvas do {hub}", key=f"reload_config_{hub}", type="primary"):
        carregar_hub_supabase(hub, atualizar_widgets=True)
        st.success(f"Configurações do {hub} recarregadas do Supabase.")
        time.sleep(0.5)
        st.rerun()

    config_hub = st.session_state.config_por_hub.get(hub, config_default())

    if f"bash_list_{hub}" not in st.session_state:
        st.session_state[f"bash_list_{hub}"] = config_hub.get("bash_list", "")
    if f"bash_v2_{hub}" not in st.session_state:
        st.session_state[f"bash_v2_{hub}"] = config_hub.get("bash_v2", "")
    ats_legado = config_hub.get("ats", "")
    if f"ats_{hub}" not in st.session_state:
        st.session_state[f"ats_{hub}"] = ats_legado
    if f"ats_am_{hub}" not in st.session_state:
        st.session_state[f"ats_am_{hub}"] = config_hub.get("ats_am", ats_legado)
    if f"ats_pm_{hub}" not in st.session_state:
        st.session_state[f"ats_pm_{hub}"] = config_hub.get("ats_pm", "")
    if f"auto_update_enabled_{hub}" not in st.session_state:
        st.session_state[f"auto_update_enabled_{hub}"] = bool(config_hub.get("auto_update_enabled", False))
    if f"auto_update_minutes_{hub}" not in st.session_state:
        st.session_state[f"auto_update_minutes_{hub}"] = int(config_hub.get("auto_update_minutes", 60) or 60)

    bash_list = st.text_area("Bash LIST / AUTH", height=180, key=f"bash_list_{hub}")
    bash_v2 = st.text_area("Bash V2", height=240, key=f"bash_v2_{hub}")

    aba_ats_am, aba_ats_pm = st.tabs(["🌅 ATs AM", "🌆 ATs PM"])
    with aba_ats_am:
        ats_am_texto = st.text_area(
            "ATs AM para buscar",
            height=170,
            placeholder="Cole as ATs do AM, uma por linha ou separadas por vírgula.",
            key=f"ats_am_{hub}"
        )
    with aba_ats_pm:
        ats_pm_texto = st.text_area(
            "ATs PM para buscar",
            height=170,
            placeholder="Cole as ATs do PM, uma por linha ou separadas por vírgula.",
            key=f"ats_pm_{hub}"
        )

    arquivo_database = st.file_uploader(
        "Anexar arquivo Database do Hub (.xlsx, .xls ou .csv)",
        type=["xlsx", "xls", "csv"],
        key=f"database_file_{hub}",
        help="A Database deve manter o nome do motorista na coluna B e o telefone na coluna I."
    )

    html('<div class="section-title">🔄 Atualização automática</div>')

    mapa_rotulos = {
        15: "15 minutos",
        30: "30 minutos",
        60: "1 hora",
        120: "2 horas",
    }

    if f"auto_interval_label_{hub}" not in st.session_state:
        st.session_state[f"auto_interval_label_{hub}"] = mapa_rotulos.get(
            int(config_hub.get("auto_update_minutes", 60) or 60),
            "1 hora"
        )

    auto_col1, auto_col2 = st.columns([1, 1.4])
    with auto_col1:
        auto_ativa = st.toggle(
            "Ativar atualização automática",
            key=f"auto_update_enabled_{hub}",
            on_change=salvar_preferencia_atualizacao_automatica,
            args=(hub,)
        )
    with auto_col2:
        intervalo_label = st.selectbox(
            "Intervalo",
            ["15 minutos", "30 minutos", "1 hora", "2 horas"],
            key=f"auto_interval_label_{hub}",
            on_change=salvar_preferencia_atualizacao_automatica,
            args=(hub,)
        )

    mapa_intervalos = {
        "15 minutos": 15,
        "30 minutos": 30,
        "1 hora": 60,
        "2 horas": 120,
    }
    auto_minutos = int(mapa_intervalos.get(intervalo_label, 60))
    st.session_state[f"auto_update_minutes_{hub}"] = auto_minutos

    # Mantém Bash e ATs sincronizados sem sobrescrever a preferência automática.
    config_anterior = st.session_state.config_por_hub.get(hub, config_default()).copy()
    config_anterior.update({
        "bash_list": bash_list,
        "bash_v2": bash_v2,
        "ats": "\n".join([ats_am_texto, ats_pm_texto]).strip(),
        "ats_am": ats_am_texto,
        "ats_pm": ats_pm_texto,
        "db_link": "",
    })
    st.session_state.config_por_hub[hub] = config_anterior
    st.session_state.db_links_por_hub[hub] = ""

    if st.session_state.get(f"auto_preferencia_salva_{hub}"):
        st.caption("✅ Preferência de atualização automática salva imediatamente.")

    render_status_atualizacao_automatica(hub)
    render_painel_saude_sistema(hub, local="config")

    col_a, col_c, col_b = st.columns([1, 1, 2])
    with col_a:
        iniciar = st.button(f"🚀 Atualizar {hub}", use_container_width=True, key=f"iniciar_{hub}", type="primary")
    with col_c:
        carregar_contatos_btn = st.button("📱 Carregar contatos", use_container_width=True, key=f"carregar_contatos_{hub}", type="primary")
    with col_b:
        somente_v2 = st.checkbox("Buscar todas as páginas do V2", value=True, key=f"somente_v2_{hub}")

    if st.button(f"💾 Salvar configurações do {hub}", use_container_width=True, key=f"salvar_config_{hub}", type="primary"):
        cfg_salvar = st.session_state.config_por_hub.get(hub, config_default()).copy()
        cfg_salvar.update({
            "bash_list": st.session_state.get(f"bash_list_{hub}", ""),
            "bash_v2": st.session_state.get(f"bash_v2_{hub}", ""),
            "ats": "\n".join([
                st.session_state.get(f"ats_am_{hub}", ""),
                st.session_state.get(f"ats_pm_{hub}", "")
            ]).strip(),
            "ats_am": st.session_state.get(f"ats_am_{hub}", ""),
            "ats_pm": st.session_state.get(f"ats_pm_{hub}", ""),
            "db_link": "",
            "auto_update_enabled": bool(st.session_state.get(f"auto_update_enabled_{hub}", False)),
            "auto_update_minutes": int(st.session_state.get(f"auto_update_minutes_{hub}", 60) or 60),
        })
        if cfg_salvar["auto_update_enabled"] and not cfg_salvar.get("auto_next_at"):
            cfg_salvar["auto_next_at"] = (
                agora_brasil() + timedelta(minutes=cfg_salvar["auto_update_minutes"])
            ).isoformat()
        if not cfg_salvar["auto_update_enabled"]:
            cfg_salvar["auto_next_at"] = ""

        st.session_state.config_por_hub[hub] = cfg_salvar
        avisar_resultado_salvamento(salvar_estado_persistido(hub), f"Configurações do {hub}")

    if carregar_contatos_btn:
        try:
            if arquivo_database is None:
                raise ValueError("Anexe o arquivo Database antes de carregar os contatos.")
            contatos_database = carregar_database_arquivo(arquivo_database)
            st.session_state.contatos_por_hub[hub] = contatos_database
            if st.session_state.rotas_por_hub.get(hub):
                st.session_state.rotas_por_hub[hub] = aplicar_contatos_nas_rotas(
                    st.session_state.rotas_por_hub[hub],
                    contatos_database
                )
            ok_salvo = salvar_estado_persistido(hub)
            st.success(f"Contatos carregados para {hub}: {len(contatos_database)}")
            if not ok_salvo:
                avisar_resultado_salvamento(False, "Contatos")
        except Exception as e:
            st.error(f"Não foi possível carregar a Database: {e}")
            log(f"Não foi possível carregar contatos do hub {hub}: {e}")

    if iniciar:
        # Grava os campos desta sessão antes de executar. Isso garante que usuários
        # diferentes usem exatamente o Bash e as ATs visíveis na tela.
        cfg_manual = st.session_state.config_por_hub.get(hub, config_default()).copy()
        cfg_manual.update({
            "bash_list": st.session_state.get(f"bash_list_{hub}", ""),
            "bash_v2": st.session_state.get(f"bash_v2_{hub}", ""),
            "ats_am": st.session_state.get(f"ats_am_{hub}", ""),
            "ats_pm": st.session_state.get(f"ats_pm_{hub}", ""),
            "ats": "\n".join([
                st.session_state.get(f"ats_am_{hub}", ""),
                st.session_state.get(f"ats_pm_{hub}", ""),
            ]).strip(),
            "db_link": "",
        })
        st.session_state.config_por_hub[hub] = cfg_manual
        salvar_estado_persistido(hub)

        sucesso = executar_atualizacao_hub(
            hub,
            tipo="Manual",
            somente_v2=somente_v2,
            arquivo_database=arquivo_database,
            exibir_mensagens=True,
        )
        if sucesso:
            time.sleep(0.8)
            st.rerun()

    for linha in st.session_state.terminal[-40:]:
        st.code(linha, language="text")


def fmt_numero(valor):
    try:
        return f"{int(valor):,}".replace(",", ".")
    except Exception:
        return "0"


def calcular_meta_bloco(total, entregues, meta_percentual):
    total = max(int(total or 0), 0)
    entregues = max(int(entregues or 0), 0)
    meta_percentual = float(meta_percentual or 95)
    target_meta = int(total * (meta_percentual / 100)) if total else 0
    target_real = (entregues / total * 100) if total else 0
    faltam = max(target_meta - entregues, 0)
    margem_nao_entregar = max(total - target_meta, 0)
    return {"total": total, "entregues": entregues, "meta_percentual": meta_percentual, "target_meta": target_meta, "target_real": target_real, "faltam": faltam, "margem_nao_entregar": margem_nao_entregar}


def render_card_meta(titulo, dados, classe_fill):
    total = dados["total"]; meta_percentual = dados["meta_percentual"]; target_meta = dados["target_meta"]; target_real = dados["target_real"]; entregues = dados["entregues"]; faltam = dados["faltam"]; margem = dados["margem_nao_entregar"]
    largura = min(max(target_real, 0), 100)
    html(f'<div class="meta-result-card"><div class="meta-result-title">📊 {titulo}: Volumetria {fmt_numero(total)}</div><div class="meta-result-line">❗ Target Meta {meta_percentual:.0f}%: Qtd pacotes <b>{fmt_numero(target_meta)}</b></div><div class="meta-result-line">📦 Target Real {target_real:.2f}% Pacotes entregues até o momento: <b>{fmt_numero(entregues)}</b></div><div class="meta-progress-bg"><div class="meta-progress-fill {classe_fill}" style="width:{largura:.1f}%;">{target_real:.1f}%</div></div><div class="meta-result-line">📉 Faltam <b>{fmt_numero(faltam)}</b> pacotes para atingir a meta</div><div class="meta-result-line">⚠️ Para alcançar {meta_percentual:.0f}% você pode NÃO entregar até <b>{fmt_numero(margem)}</b> pacotes</div></div>')


def calcular_resultado_consolidado(total_am, entregues_am, total_pm, entregues_pm, meta_percentual):
    am = calcular_meta_bloco(total_am, entregues_am, meta_percentual)
    pm = calcular_meta_bloco(total_pm, entregues_pm, meta_percentual)
    consolidado = calcular_meta_bloco(am["total"] + pm["total"], am["entregues"] + pm["entregues"], meta_percentual)
    return {"AM": am, "PM": pm, "Consolidado": consolidado}


@st.dialog("Calcular Meta")
def dialog_calcular_meta():
    hub_dialog = st.session_state.get("hub", "LPE-12")
    html(f'<div class="meta-form-title">🎯 Calcular Meta - {hub_dialog}</div>')
    html('<div class="meta-section-title">🌅 AM</div>')
    col_am1, col_am2 = st.columns(2)
    with col_am1: total_am = st.number_input("Total AM", min_value=0, step=1, placeholder="Ex: 12452", key="calc_total_am")
    with col_am2: entregues_am = st.number_input("Entregues AM", min_value=0, step=1, placeholder="Ex: 10718", key="calc_entregues_am")
    html('<div class="meta-section-title">🌆 PM</div>')
    col_pm1, col_pm2 = st.columns(2)
    with col_pm1: total_pm = st.number_input("Total PM", min_value=0, step=1, placeholder="Ex: 9446", key="calc_total_pm")
    with col_pm2: entregues_pm = st.number_input("Entregues PM", min_value=0, step=1, placeholder="Ex: 2014", key="calc_entregues_pm")
    meta_percentual = st.number_input("Meta desejada", min_value=1.0, max_value=100.0, value=95.0, step=1.0, key="calc_meta_percentual")
    if st.button("Calcular AM / PM / Consolidado", use_container_width=True, type="primary"):
        st.session_state.consolidado_resultado = calcular_resultado_consolidado(total_am, entregues_am, total_pm, entregues_pm, meta_percentual)
        st.rerun()
    if st.button("Fechar", use_container_width=True):
        st.rerun()


def render_consolidado():
    render_header(titulo="Consolidado", subtitulo="Visão consolidada dos hubs e cálculo de meta por janela AM/PM.")

    linhas_consolidado = []
    for hub_nome in hubs_visiveis_usuario():
        dados_hub = st.session_state.hubs.get(hub_nome, hub_default())
        volume = int(dados_hub.get("Volume", 0) or 0)
        entregues = int(dados_hub.get("Entregues", 0) or 0)
        linhas_consolidado.append({
            "Hub": hub_nome,
            "Volume": volume,
            "AM": int(dados_hub.get("Volume AM", 0) or 0),
            "PM": int(dados_hub.get("Volume PM", 0) or 0),
            "Entregues": entregues,
            "DS": f"{(entregues / volume * 100) if volume else 0:.1f}%",
            "Rotas": int(dados_hub.get("Total de Rotas", 0) or 0),
            "Atualizado": dados_hub.get("Última Atualização", "Sem atualização"),
        })
    if linhas_consolidado and pd is not None:
        st.dataframe(pd.DataFrame(linhas_consolidado), use_container_width=True, hide_index=True)
    elif linhas_consolidado:
        st.table(linhas_consolidado)

    if st.button("🎯 Calcular Meta", type="primary"):
        dialog_calcular_meta()
    resultado = st.session_state.get("consolidado_resultado")
    if not resultado:
        st.info("Clique em Calcular Meta para informar os dados AM/PM e gerar o consolidado.")
        return
    render_card_meta("AM", resultado["AM"], "meta-am-fill")
    render_card_meta("PM", resultado["PM"], "meta-pm-fill")
    render_card_meta("Consolidado", resultado["Consolidado"], "meta-consolidado-fill")



# =========================================================
# ACEITE DE ROTAS / WHATSAPP - V2 (FILA DE DISPAROS)
# =========================================================
def ler_romaneio_aceite(arquivo):
    """Lê a aba Plano de expedição e retorna Rota, AT, Gaiola e Driver."""
    if arquivo is None:
        return []
    nome = arquivo.name.lower()
    registros = []

    def adicionar(rota, at, gaiola, driver):
        driver = str(driver or "").strip()
        gaiola = str(gaiola or "").strip()
        if not driver or normalizar_nome(driver) in {"driver planejado", "driver"}:
            return
        registros.append({"Rota": str(rota or "").strip(), "AT": str(at or "").strip(), "Gaiola": gaiola, "Driver": driver})

    if nome.endswith((".xlsx", ".xlsm")):
        if openpyxl is None:
            raise ValueError("Para ler o romaneio XLSX, instale openpyxl.")
        wb = openpyxl.load_workbook(BytesIO(arquivo.getvalue()), data_only=True, read_only=True)
        alvo = next((x for x in wb.sheetnames if normalizar_nome(x) == "plano de expedicao"), None)
        if not alvo:
            raise ValueError("Não encontrei a aba 'Plano de expedição' no romaneio.")
        ws = wb[alvo]
        for row in ws.iter_rows(min_row=2, values_only=True):
            if len(row) >= 23:
                adicionar(row[0], row[1], row[2], row[22])
    elif nome.endswith(".xls"):
        if pd is None:
            raise ValueError("Para ler XLS, instale pandas e xlrd.")
        xls = pd.ExcelFile(BytesIO(arquivo.getvalue()))
        alvo = next((x for x in xls.sheet_names if normalizar_nome(x) == "plano de expedicao"), None)
        if not alvo:
            raise ValueError("Não encontrei a aba 'Plano de expedição' no romaneio.")
        df = pd.read_excel(BytesIO(arquivo.getvalue()), sheet_name=alvo, header=0)
        for _, row in df.iterrows():
            vals = row.fillna("").tolist()
            if len(vals) >= 23:
                adicionar(vals[0], vals[1], vals[2], vals[22])
    else:
        raise ValueError("O romaneio deve ser .xlsx, .xlsm ou .xls")

    unicos, vistos = [], set()
    for item in registros:
        chave = (normalizar_nome(item["Driver"]), item["AT"], item["Gaiola"])
        if chave not in vistos:
            vistos.add(chave); unicos.append(item)
    return unicos


def mensagem_aceite_driver(nome, gaiola, hub):
    primeiro_nome = str(nome or "").strip().split()[0].title() if str(nome or "").strip() else "Driver"
    return f"""🚨 *VOCÊ FOI ESCALADO!!* 🚨

Olá, *{primeiro_nome}*!

Você foi escalado para a rota/gaiola *{gaiola}*.

✅ Se você realmente for comparecer, *ACEITE A ROTA* no seu aplicativo.

❌ Se não conseguir comparecer, *RECUSE A ROTA* no aplicativo e responda esta mensagem explicando o motivo.

⏰ *ATENÇÃO:* você tem *1 HORA a partir do recebimento desta mensagem* para realizar o aceite ou a recusa.

*{hub} | Operação*"""


def link_whatsapp_aceite(nome, telefone, gaiola, hub):
    telefone = limpar_telefone(telefone)
    if not telefone:
        return ""
    texto = mensagem_aceite_driver(nome, gaiola, hub)
    return "https://api.whatsapp.com/send?phone=" + telefone + "&text=" + quote(texto)


def _aceite_fila_key(hub): return f"aceite_fila_{hub}"
def _aceite_pos_key(hub): return f"aceite_pos_{hub}"
def _aceite_hist_key(hub): return f"aceite_historico_{hub}"


ACEITE_TABELA_HISTORICO = "aceite_historico"


def aceite_salvar_item_supabase(item):
    """Grava o envio no Supabase (sem o telefone: ele continua só na base de contatos do hub)."""
    if not supabase_configurado():
        return False
    try:
        sb = get_supabase()
        dados = {k: v for k, v in item.items() if k != "Telefone"}
        sb.table(ACEITE_TABELA_HISTORICO).upsert({
            "id": item["id"],
            "hub": item.get("hub", ""),
            "dados": dados,
            "prazo_iso": item.get("prazo_iso", ""),
            "atualizado_em": agora_brasil().isoformat(),
        }, on_conflict="id").execute()
        return True
    except Exception as e:
        registrar_erro_persistencia(f"Aceite: não consegui gravar o envio no Supabase: {e}")
        return False


def aceite_carregar_historico_supabase(hub, historico):
    """Mescla no histórico da tela os envios de HOJE feitos por qualquer analista deste hub."""
    if not supabase_configurado():
        return
    chave_ts = f"_aceite_hist_ts_{hub}"
    if time.time() - st.session_state.get(chave_ts, 0) < 45:
        return
    st.session_state[chave_ts] = time.time()
    try:
        sb = get_supabase()
        inicio_dia = agora_brasil().replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        resp = (sb.table(ACEITE_TABELA_HISTORICO).select("id,dados,atualizado_em")
                .eq("hub", hub).gte("atualizado_em", inicio_dia).order("atualizado_em").execute())
        ids = {x.get("id") for x in historico}
        contatos = st.session_state.contatos_por_hub.get(hub, {})
        for row in resp.data or []:
            d = row.get("dados")
            if not isinstance(d, dict) or d.get("id") in ids:
                continue
            d = dict(d)
            d["Telefone"] = buscar_contato_motorista(d.get("Driver", ""), contatos) or ""
            historico.append(d)
        historico.sort(key=lambda x: x.get("prazo_iso", ""))
    except Exception as e:
        registrar_erro_persistencia(f"Aceite: não consegui carregar o histórico do Supabase: {e}")


def render_aceite_rotas(hub):
    html(f'<div class="section-title">📲 Aceite de Rotas - {hub}</div>')
    st.caption("V2: selecione os drivers, monte uma fila e abra cada conversa no WhatsApp Business com a mensagem pronta. O envio é confirmado manualmente no WhatsApp.")

    cbase, crom = st.columns(2)
    with cbase:
        st.markdown("#### 1. Base de Drivers")
        base = st.file_uploader("Base SPX (.csv, .xlsx ou .xls)", type=["csv", "xlsx", "xls", "xlsm"], key=f"aceite_base_{hub}", help="Na base SPX atual são usados Driver Name e Phone Number.")
        if st.button("📱 Carregar / atualizar base", key=f"aceite_carregar_base_{hub}", use_container_width=True, type="primary"):
            try:
                if base is None: raise ValueError("Selecione a Base de Drivers.")
                contatos = carregar_database_arquivo(base)
                st.session_state.contatos_por_hub[hub] = contatos
                ok_salvo = salvar_estado_persistido(hub)
                st.success(f"Base carregada: {len(contatos)} drivers com telefone.")
                if not ok_salvo:
                    avisar_resultado_salvamento(False, "Base de drivers")
            except Exception as e: st.error(f"Erro ao carregar a base: {e}")
        st.info(f"📱 Base atualmente disponível para {hub}: **{len(st.session_state.contatos_por_hub.get(hub, {}))} contatos**")

    with crom:
        st.markdown("#### 2. Romaneio do dia")
        romaneio = st.file_uploader("Romaneio (.xlsx, .xlsm ou .xls)", type=["xlsx", "xlsm", "xls"], key=f"aceite_romaneio_{hub}", help="Aba Plano de expedição: A=Rota, B=AT, C=Gaiola e W=Driver planejado.")
        if st.button("📄 Processar romaneio", key=f"aceite_processar_{hub}", use_container_width=True, type="primary"):
            try:
                if romaneio is None: raise ValueError("Selecione o romaneio do dia.")
                registros = ler_romaneio_aceite(romaneio); contatos = st.session_state.contatos_por_hub.get(hub, {})
                cruzados = []
                for r in registros:
                    telefone = buscar_contato_motorista(r["Driver"], contatos)
                    item = dict(r); item["Telefone"] = telefone; item["Status"] = "✅ Pronto" if telefone else "⚠️ Sem telefone"; item["Selecionar"] = bool(telefone); cruzados.append(item)
                st.session_state[f"aceite_cruzados_{hub}"] = cruzados
                st.session_state[f"aceite_data_{hub}"] = agora_brasil().strftime("%d/%m/%Y %H:%M")
                st.session_state.pop(_aceite_fila_key(hub), None); st.session_state.pop(_aceite_pos_key(hub), None)
                st.success(f"Romaneio processado: {len(cruzados)} drivers escalados.")
            except Exception as e: st.error(f"Erro ao processar o romaneio: {e}")

    dados = st.session_state.get(f"aceite_cruzados_{hub}", [])
    if not dados:
        st.info("Carregue a Base de Drivers e processe o romaneio para montar os disparos."); return

    historico = st.session_state.setdefault(_aceite_hist_key(hub), [])
    aceite_carregar_historico_supabase(hub, historico)
    agora = agora_brasil()
    enviados = len([x for x in historico if x.get("status") == "Enviado"])
    vencidos = 0
    for x in historico:
        try:
            if x.get("status") == "Enviado" and datetime.fromisoformat(x.get("prazo_iso", "")) < agora: vencidos += 1
        except Exception: pass
    total = len(dados); prontos = sum(1 for x in dados if x.get("Telefone")); sem_tel = total-prontos
    m1,m2,m3,m4,m5 = st.columns(5)
    m1.metric("Escalados", total); m2.metric("Prontos", prontos); m3.metric("Sem telefone", sem_tel); m4.metric("Enviados", enviados); m5.metric("Prazo vencido", vencidos)

    st.markdown("#### 3. Selecione os drivers")
    selecionados = []
    if pd is not None:
        df = pd.DataFrame(dados); ordem=["Selecionar","Rota","AT","Gaiola","Driver","Telefone","Status"]; df=df[[c for c in ordem if c in df.columns]]
        editado = st.data_editor(df, hide_index=True, use_container_width=True, disabled=["Rota","AT","Gaiola","Driver","Telefone","Status"], key=f"aceite_editor_{hub}")
        selecionados = editado[(editado["Selecionar"] == True) & (editado["Telefone"].astype(str) != "")].to_dict("records")
    else: st.dataframe(dados, use_container_width=True)
    st.caption(f"Processado em {st.session_state.get(f'aceite_data_{hub}', '-')}. **{len(selecionados)} drivers selecionados.**")

    fila = st.session_state.get(_aceite_fila_key(hub), [])
    if not fila:
        if st.button(f"📲 INICIAR FILA COM {len(selecionados)} DRIVERS", type="primary", use_container_width=True, disabled=not selecionados, key=f"aceite_iniciar_fila_{hub}"):
            st.session_state[_aceite_fila_key(hub)] = selecionados
            st.session_state[_aceite_pos_key(hub)] = 0
            st.rerun()
        exemplo = next((x for x in dados if x.get("Telefone")), dados[0])
        with st.expander("👁️ Prévia da mensagem"):
            st.text_area("Mensagem", value=mensagem_aceite_driver(exemplo.get("Driver"), exemplo.get("Gaiola"), hub), height=280, disabled=True, key=f"aceite_preview_{hub}")
        return

    pos = int(st.session_state.get(_aceite_pos_key(hub), 0) or 0)
    if pos >= len(fila):
        st.success(f"✅ Fila concluída. {len(fila)} drivers foram percorridos.")
        if st.button("🆕 Encerrar fila e voltar à seleção", use_container_width=True, key=f"aceite_encerrar_{hub}"):
            st.session_state.pop(_aceite_fila_key(hub), None); st.session_state.pop(_aceite_pos_key(hub), None); st.rerun()
    else:
        atual = fila[pos]
        st.markdown("#### 4. Fila de disparos")
        st.progress((pos+1)/len(fila), text=f"Driver {pos+1} de {len(fila)}")
        c1,c2,c3,c4 = st.columns([2.2,1,1.5,1.5])
        c1.markdown(f"**{atual.get('Driver','')}**"); c2.markdown(f"**Gaiola:** {atual.get('Gaiola','')}"); c3.markdown(f"**AT:** {atual.get('AT','')}"); c4.markdown(f"**Telefone:** {atual.get('Telefone','')}")
        st.text_area("Mensagem preparada", value=mensagem_aceite_driver(atual.get("Driver"), atual.get("Gaiola"), hub), height=250, disabled=True, key=f"aceite_msg_fila_{hub}_{pos}")
        link = link_whatsapp_aceite(atual.get("Driver"), atual.get("Telefone"), atual.get("Gaiola"), hub)
        st.markdown(f'<a href="{link}" target="_blank" style="display:block;text-align:center;padding:14px 18px;border-radius:10px;background:#25D366;color:white;text-decoration:none;font-weight:900;font-size:17px;">📲 ABRIR NO WHATSAPP BUSINESS</a>', unsafe_allow_html=True)
        st.caption("Envie a mensagem no WhatsApp e depois volte aqui para registrar o envio e avançar para o próximo driver.")
        b1,b2,b3 = st.columns([1.5,1,1])
        with b1:
            if st.button("✅ ENVIADO — PRÓXIMO DRIVER", type="primary", use_container_width=True, key=f"aceite_enviado_{hub}_{pos}"):
                envio = agora_brasil(); prazo = envio + timedelta(hours=1)
                item_aceite = ({"id":uuid.uuid4().hex,"hub":hub,"Driver":atual.get("Driver",""),"Rota":atual.get("Rota",""),"AT":atual.get("AT",""),"Gaiola":atual.get("Gaiola",""),"Telefone":atual.get("Telefone",""),"enviado_em":envio.strftime("%d/%m/%Y %H:%M"),"prazo":prazo.strftime("%d/%m/%Y %H:%M"),"prazo_iso":prazo.isoformat(),"status":"Enviado","usuario":st.session_state.get("usuario_login","")})
                historico.append(item_aceite)
                if not aceite_salvar_item_supabase(item_aceite) and supabase_configurado():
                    st.toast("Envio registrado só nesta tela: falha ao gravar no Supabase.", icon="⚠️")
                st.session_state[_aceite_pos_key(hub)] = pos+1; st.rerun()
        with b2:
            if st.button("⏭️ PULAR", use_container_width=True, key=f"aceite_pular_{hub}_{pos}"):
                st.session_state[_aceite_pos_key(hub)] = pos+1; st.rerun()
        with b3:
            if st.button("🛑 CANCELAR FILA", use_container_width=True, key=f"aceite_cancelar_{hub}_{pos}"):
                st.session_state.pop(_aceite_fila_key(hub), None); st.session_state.pop(_aceite_pos_key(hub), None); st.rerun()

    if historico:
        st.markdown("#### 5. Histórico de hoje")
        hist_exibir=[]; agora=agora_brasil()
        for x in reversed(historico):
            y=dict(x)
            try: y["Situação"] = "🔴 Prazo encerrado" if datetime.fromisoformat(y.get("prazo_iso","")) < agora else "🟢 Dentro do prazo"
            except Exception: y["Situação"] = y.get("status","")
            y.pop("prazo_iso", None); y.pop("id", None); hist_exibir.append(y)
        st.dataframe(hist_exibir, hide_index=True, use_container_width=True)



# =========================================================
# CAPTAÇÃO DE DRIVERS (dados autorizados, sem telefones)
# =========================================================
import zlib as _capt_zlib
import sqlite3 as _capt_sqlite

CAPTACAO_DB_PATH = BASE_DIR / "captacao_drivers.sqlite3"
CAPTACAO_STATUS = ["Não contatado", "Tentativa de contato", "Interessado", "Em negociação", "Captado", "Indisponível"]
CAPTACAO_PRIORITARIOS = ["Baixa Verde", "Passarinho - 02", "Ouro Preto", "Caixa D'Agua", "Agamenon Magalhães", "Monjope", "Casa Caiada Praia", "Peixinhos", "Nossa Sra. da Conceição", "Igarassu Centro", "Janga", "Jardim Atlântico - z", "Sapucaia", "Águas Compridas"]
CAPTACAO_SEED = "eNrFXN1u4ziWfhUhN3tTu6BI/fYdbTMOq2UpK9nuTg0GBVXFW+NGyi44zkzvLOZiX2XmYjDPUS+2h1Ysy+KRRDrubaCrHTtIIvL8fec7P3/4n5vH3frPq93H9ePND55HY8+L3t1sVn/5+Pr5pvy6uvnh5n1WCKcQS5HLNHOmCzERhTPhTiGTJb95d/N5+/Xb02q/evxY7j9+3r5s9jc/EPj46eV5v9o93/zwh5v35e5x/dXh+6fvf9/s15+3zr87f4UfzddbZ7L9vIIvx+Vz6YzLdflYOvc7eIXPZuWu3Hx5Kb+tHAlv35fwNXyivjXalo54/raCt9//WZ7/PLy7L18c/rXcrZ628C7dPsM3i135Hw789vF283m1/v7P7/9Q3xuvNvvd1oEfeFo/79XP8q/fyt328AW8OiP4E5/V29l2s1dPWpSbfenMV7vVX6s/Bb98t978SR2KuOrnPu1WL87KSdZfy5s/vrvZbj5t1QVsvnx8vav1dvNxv1a364YxJSRgMf3bu5ZAPEII7RSImPF0IRInEXIunDyb5BJEU7xNHpgQzi+2404agnwPIitb0jIVx/BluXBdnh9rl+XSKPbwy+KZcy8meebwZKk0VzijXM4zs5s6k6W6jNX++7+eMQWcrNQP7bZGEocjuEw7BPMpY9ghxokYibzIUvX0iZhlhVPwdJ4Zi1sXSZ9NnItLNzXNZFqGynf7l52TvGwev+xWG/QjaSTrkNIYuSYaRiF2TTOeywxsYSrUK1xVkS0+cGcmksy5lcldZndd19Ra0FBP11pGaESwkyQiS3k+AXebzSqdPRzF7PlPStqSS1twRuYWB7H+4PApjfEH5+nB1mZZLmfOOMtzIbmTyJnhwyO6cw+n2K8/rVA1wtRRd8k9kQSXtvwC339+fnGq367+9Bc44Wa7cWbll/LpT9//sVI3vFw/lU7+siufzDw9dd32bTIGASD0sdvkiSyU1Vf270wWPAdnD9qQJXIpZM4vcGImQmcuiyNd6Iy6KEJIFjwF7zpa/OdC5PDPyeUIni4DpeW5aUwajj2NIJO9KInvVnsz62NxwPQAS0OCu1ueTpXLgBOJfJ45P/OlVLcvueFRvv8vqNcz+Iiv33brx/JZU0lqZnquz7z2U7ModPFIlyzGvHBG4oPIc3B6PB+DlgBis4Nq52ZgGznO7MzkjFEY0ram0TAMogiVTC7HlVvkyeRwNmHhWk5+EbHu8zhfndvkAIFPmK8JKfaohx7gPZeJsujbnKdjWYyzKyFpc8CLiXQAhzcCyives7I/cHvMpZr9ETfyGQpwlzKVY7konFsI6Nw22dAiiMkTusz19CcEx+GjSGOcPxRzyUEDR/kC/p/yYixnAiBZ/bDO+0Uqs/xy52eXNDUka22EYYhBakpYhIonh2A05s4Izg8vYII8zxdw7HuRm8ck7MSdJ2uo2+mYl6AZBv9pLhU0MaAuKmaeJ4C1j4GgkuvEEn335Awtr4O4JSO8g2CmxddPAErOwZNVhsKIHwWaXwNnHcZ4hsIXEwDdtemCWhx8HHfmuUwnfCIMbwtBc53wD0N2po6bUubpjjt0A9wnzTJZABIfZam85ePX9AK0gKf8okwSk2zjpCelQc6s39EBhs63u93q2ZmWT38+5nG9ONjklmJwDUQ3mDhy0fA2TcREhbc7keZSIcHaG1rk3CbR6zze9cD7S7xEzHwW6IdmoYcGA0gt5T0cVWZTiAc8H2UFt4xZx7iKecWW88OCghnScn1N390IAhyK6X9MRCEPMFI2XR58ANjrjpuierkvv63BpR10flSufy2d5Wr3uDKDDVGoJc0MpAOnwR75J5EsZQEP/uD8KBLAvnNFmBwVsAcnejYpqG58J1vVDa4zg9GIJQwAXJuHIHHsu66LwFU/CDqpxjqnb2R4tqj16owKhdwo9JCTBBRNpX/kP6kkdTFdFHNFq6QTObOnTYeozeHY3MGPIa7f5BIoIBftEogPiS0OW8Em7mqrrqjj6zmqCwGryTldH/yULmzCaNiptjyf3y3yo99aCkiKx/niw1vS4IE8qesCBmi4los3Yk/PNOZNhkR8D5Jw7G4JGuJ/kuBawZQg25lkrwlAHznpdpKT280v22+rTmrtFcKaHIGGhOhHcEmE+wKRy/GPzk8HqHpE9f1YjrWimiE7aHwEcMwuCSKd7PEj3JI5hDfhTEU+U0loukgrlrjpou+zdG7r2WxohG6MZeQK2kYxSP/hGHe23r2s1rtLXK2JZhEvZHq8DGjk47z9Qn6oCxCHusPF1Jsdh2PkRKnLEBULKEX5xCo4QqKTObmA1wHO2TctMXYUJ05lVzP/N1ABRvUJ0VO9ENBfGaud7rm0Gordqg+bpWZGXi4KfV0XQ/AbKIKfKWSTKMCeqrxciW4o2Ptd4N0Zbfflf22/HEojTUjfqH+YF01Onr+mKWpu4iz1PcfImsTv4Y/vWnmFpX0DWNKpLxa5ACM7CrEPo6KZVqQZ3HK3VbCu6Nc4sAEzYEQCNJSzdVVGMABcHdFvgsR4ABrlEP8BQ/L8oSjOMsTqXpTzuz73iRKBb4M/xI0DhlhVZ22IO7LgI7Csup/AojZb+wkTTBB5NNQ5uECVxVHyRaRyyRPnVuR5Ze0KEMyEnNiR0Zd3h6BkXI+rRNKlrn6Lovz28rn6m1eIFMpfTP6Nw6PCW6RcNy8/lb+Ubc/UjBYN3HFyZ8fsqC+EnKnwWTxpcwf3q/Wv6v2zHlRqv4lFFwPVCqMI6UeAZDKKUa2/5wvAMjWrN5d8mpnhfZOoOlh+OumYwdmi0IsiLRugYUzxuilPJ1VvTQ14+i3aG84UTSRAIt9F+GfCPJSJmfCZqqUfob5lDeKkSgaPFniuSxDQ63vExetBafpQKE5l/OoS+1EGHaiWG3htL45CvTOIBcx18UJOLl/rdXcimYvcOZSRi4OsIZEVH0wTpX7qxpJeJwEgjVCD5KobxOsq8UuujiAgCtXkVdUkdA1u/TJumYTUd2lbl1kUMUpwopaDDGYjkU8dsVBRK7PvaamrgIOov9Wy2ORgq0BiIqiIUsSnBMpQ8PQ84cqhpDyZOEtejME2hColHvStExnRN/dC1fGyg3QzkaYbkEjPEz24hQDPE6vq6IF0OzRk5P327w6RKaeAao6SL+kTG24DawEaPUYPkhJ1pDandZVbCHVtYyx0XRT48QlfNDsPZlnOZWGWkeDnbt4MctN2fdv9CbVtHgy2SAJX00/qxX6MepspH+US4HqNXm5lms3n0hKwvzPBxWYXYlq/bXmuGvcOyczkEmOf+VoApTEgp4426vy8sDsXadbssrUrH3RdJWaRnSlB8/hGR6bU09MpqkpJ/ZihkdxaNZwNtyuYOhRb2Yau7j58gPfoQedcHZM3AVyzo8kUBts2OJKY+JTqQTXyI9pZeeCqHfq1saR61qrH1JnyiUju+G9Fdw+0K5m5BisphoGPEBM0ZjSmHUUNkcOFgJGKYi5uuYJVry1ZRgJ1hxpxLLBvl4/CC1nWISB0AXt5SMGH4M071fxH7bvqHg3RxGa/33BAFBGik5CeB/86iwxLOZ5nKo9Z8mQMvkkeXNND/sY+0hP06rMGu0YOwDNBiBBZFDQZ7yKqemTr2YdePENs6w4NJqldgmhBzI7weyXa6ZJ6RT9VhUXPc57qDexUU92bzJRd5cOI9oxCrRTKmGrTRPFdobpTHkSS1L3vNRC2mT94WwnUhjPt7IcYhIn2zSRdOtwS1VE1EJ3tKMacGkzVqZzHrVPAVa2+bPV6zKFKY+YmaKT7QdenHp5kP61+ddLV7r8dvnnclY8reIpn+PqXg16+wVe8qcUqgmPos32AvmIXLRmLRBaHgRPu3MLXP5+0144QsWgb8twwJFTPLyOGD3VNxcPygCvUABJAidskywFIyNQAVWhXbgdkXT1JYV5ECRoY7yCMq7aIJLt/DRxiouaQCjO6xYokjQIKz6c/G+3oOakHqEeAtou5bYOo+RyqkY8wOCB1WUgQyosR2jN+NOPzO7EwIKjd4da6weqQ+QyrzjFZVIkJ9f3Q0xMqD5Qg7DBpuAqe88X7zIac1Z+y9rJnRXdjj8oYC/WmX3hwiiPLqsxzJPROBPM1uj0HOKO3tbUG4BPaFQsaRbHn9kzQTxQ7azuA9abnpHEcER0Ie0GEO7QZX+SHHrXDA18yC4yF4pY2Xdy1YXBgyG3iWFdAFhDPx1u4C9W+rQrXAOq4XSWOJ4nZM7kxMvnhgY1HvfVBoeZcH5xUJgelybPxnWGJy4ApwOsZb9K2kJFQyytpGMVw/2j4lNOs6pc1GBulv13ahWrfW5OxMzv4/0/NGoUM3d6G87bfpr+gRdn1ZXlHz9Gd7b21JUFt9oj1qjPzQry9bZyIpWzQBNy55/JnbshumRKvupwbQj27al1LTBCuT+JYJ7IgbHl4pafqaVe916ICWD2dGK1Q0JJXbUHnbSa1kSL6fHbeoy62DNOmm6tzOAadZD23k4YYBmtwLetGpnRshg67+vHM2xaNGQaLiU3Xi71An1oD+2HE710x0oB5g0V495qciTXdYVP/boi/q6RiOa0yOJvXUMkLOG0aYks3IFwHeBPFKwE8XcjkTuQz4bwXeZbKWdbo/7totKe936rhHgwWW5z5kJbhGUwytvhM1A00RGu6l8JQt/QI2dRrXI8smtc62pyHxsLryDo0MdNGFiY0hqsmT7BWgyjoWLE0htT+uODlUEn58Bt5CxPQQHw31BkiALgs7mVhcq6WaB0LQamYG7bkXHU22SAt6Ju369yRYHBxhIVhiKCtoAN4qAT0kC0r7q8qils1+aBdEfrZTC7FSC1Y5CNaDRHS7104ctwrI9Nqxv86HN3A+J7Z4MnFrR6EBZGnF5Ij6uEzTNUEf105PqTghaGYTVPwwGXIaiOIgWGI81IZ5NwJaCAYbjq9k2DEv1e5llDiUgxouSEeqBWTIZwZH9/xSXYsZwLasi49/55LYgiJg5AiPWnEJx0DijxNuSNmMpH80JGw5NmxQmfKKZjziGaNV/3tR0aOJaLMQydNUbc5eVC90Wreei5TkTzUKZszV5vxDMnxOlXrgGhXyrksmyGNMFU/SB/efzPARDbwlDEnMpA5GtkCI/o+OUZDEqA0rlJ+KV77lQ5ToRMF14tFca2dbBrIGPQKvVvcTgD7LKexTomRVRnDC2ZNe7LdIGREC/KE+CHr7QM98LYDjXwtA7ywf7N/cxF2icNGaNuk1r0wzr7rinpBoBPnlIX4sr66egEJaQpRMHPGfHaf2U+vGALr4ZZSq1yt10Jq8gvfFd0xmYq0StgOahLXjeFFh3Nx3FGMPMA51Vpwf1rMeaiQ/34LWU18bERdhBl1WeyjEP5uMVVrISsTPzXrFmpSphp+fvuAzOBSEAtcHsURox4yZgXBxe9eaqJxOzaLjQ0GjTUu4hRr7TdpkYCAe0A8BoGTdx0RsNJRfgd4LMfcurfkjCo5P3RvIaYDblwJ96Dr3QZ4SqMaQhBoK0gZ5PcsQuOgrMrehRhx1d/e4At7h4S93pDY37dhz5rYd6wog/IhH9FdhgJsnWNo+bFPY4D57shNtH7+nnqb5U6/t656NbgxCNy+HkvAPomP1txS8dCc2LNZvdu13szkKeMA66hTbWz4qGy2mCZcQYzR647g1+U+Nr7SYh21yRFCSBmoHrThc7S1EfQQHvjk5I9sjM0Y/4WDySz0Q31FnGqawK3o2BRYjf/ZdwSaeuGutSNGtx/4rp6vEdfD227Eslp4V1eWrZb4WM7BwOOxGFs+TH2KNzyrNhSuJpjVfm9+YXNWb8mzb6OhfappMKJrnx1d0QvGajdSW+MhrWHE70DUMhVSEXnVckyr+79eBhzFaqoCQZAu8wLSsxFILQlp131n2SK3XVk9tMrGxNkELERWrQJyCdAAlC9GIi2O7XCv42p2im+hmCY7SkMae+Hf/vh/ayy0zw=="


class _CaptConexao(_capt_sqlite.Connection):
    """Conexão que, ao sair do 'with', confirma E fecha (antes ficava aberta até o GC)."""
    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def captacao_conectar():
    con = _capt_sqlite.connect(str(CAPTACAO_DB_PATH), timeout=15, factory=_CaptConexao)
    con.row_factory = _capt_sqlite.Row
    con.execute("PRAGMA busy_timeout=15000")
    try:
        con.execute("PRAGMA journal_mode=WAL")
    except Exception:
        pass
    con.execute("""CREATE TABLE IF NOT EXISTS drivers (
        driver_id INTEGER PRIMARY KEY, nome TEXT NOT NULL, ats INTEGER NOT NULL DEFAULT 0,
        clusters TEXT NOT NULL DEFAULT '[]', onboarding INTEGER,
        atualizado_em TEXT NOT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS acompanhamento (
        hub TEXT NOT NULL, driver_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'Não contatado',
        observacao TEXT NOT NULL DEFAULT '', atualizado_em TEXT NOT NULL,
        PRIMARY KEY (hub, driver_id))""")
    return con


def captacao_nome_cluster(valor):
    """Remove numeração de exibição do SPX sem confundir clusters 01/02."""
    nome = re.sub(r"^\s*\d+\s*[.)]\s*", "", str(valor or "")).strip()
    nome = re.sub(r"\s+", " ", nome)
    return nome


def captacao_chave_cluster(nome):
    """Chave estável para consolidar diferenças de caixa, acentos e espaço."""
    return normalizar_nome(captacao_nome_cluster(nome))


def captacao_clusters_unicos(valores):
    """Padroniza rótulos repetidos mantendo distinção entre Passarinho 01/02."""
    unicos = {}
    for valor in valores or []:
        nome = captacao_nome_cluster(valor)
        chave = captacao_chave_cluster(nome)
        if not chave:
            continue
        if chave not in unicos:
            unicos[chave] = nome
    return list(unicos.values())


CAPTACAO_TABELA_DRIVERS = "captacao_drivers"
CAPTACAO_TABELA_ACOMP = "captacao_acompanhamento"
_UTC = ZoneInfo("UTC")


def _capt_parse_iso(valor):
    try:
        d = datetime.fromisoformat(str(valor or "").replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=FUSO_BRASIL)
    except Exception:
        return datetime(1970, 1, 1, tzinfo=_UTC)


def _capt_supabase_paginado(tabela, coluna_ordem, filtros=None, tamanho=1000):
    """Lê a tabela inteira em páginas (o Supabase devolve no máximo 1000 linhas por consulta)."""
    sb = get_supabase()
    if not sb:
        return None
    linhas, inicio = [], 0
    while True:
        q = sb.table(tabela).select("*")
        for k, v in (filtros or {}).items():
            q = q.eq(k, v)
        lote = q.order(coluna_ordem).range(inicio, inicio + tamanho - 1).execute().data or []
        linhas.extend(lote)
        if len(lote) < tamanho:
            return linhas
        inicio += tamanho


def captacao_espelhar_drivers(linhas):
    sb = get_supabase()
    if not sb or not linhas:
        return False
    try:
        for i in range(0, len(linhas), 500):
            sb.table(CAPTACAO_TABELA_DRIVERS).upsert(linhas[i:i + 500], on_conflict="driver_id").execute()
        return True
    except Exception as e:
        registrar_erro_persistencia(f"Captação: falha ao espelhar a base de motoristas no Supabase: {e}")
        return False


def captacao_restaurar_drivers_supabase():
    """Recria o SQLite local a partir do Supabase (ex.: depois de um reinício do servidor)."""
    if not supabase_configurado():
        return 0
    try:
        linhas = _capt_supabase_paginado(CAPTACAO_TABELA_DRIVERS, "driver_id")
    except Exception as e:
        registrar_erro_persistencia(f"Captação: falha ao restaurar motoristas do Supabase: {e}")
        return 0
    if not linhas:
        return 0
    n = 0
    with captacao_conectar() as con:
        for r in linhas:
            try:
                clusters = r.get("clusters")
                if not isinstance(clusters, str):
                    clusters = json.dumps(clusters or [], ensure_ascii=False)
                con.execute("""INSERT OR REPLACE INTO drivers(driver_id,nome,ats,clusters,onboarding,atualizado_em)
                    VALUES(?,?,?,?,?,?)""",
                    (int(r["driver_id"]), str(r.get("nome") or ""), int(r.get("ats") or 0), clusters,
                     r.get("onboarding"), str(r.get("atualizado_em") or agora_brasil().isoformat())))
                n += 1
            except Exception:
                continue
    return n


def captacao_espelhar_acompanhamento(linhas):
    sb = get_supabase()
    if not sb or not linhas:
        return False
    try:
        for i in range(0, len(linhas), 500):
            sb.table(CAPTACAO_TABELA_ACOMP).upsert(linhas[i:i + 500], on_conflict="hub,driver_id").execute()
        return True
    except Exception as e:
        registrar_erro_persistencia(f"Captação: falha ao gravar acompanhamento no Supabase: {e}")
        return False


def captacao_sincronizar_acompanhamento(hub, forcar=False):
    """Mescla SQLite local <-> Supabase para o hub. Vence o registro mais recente; o que só existe
    (ou é mais novo) de um lado é copiado para o outro. Limitado a 1 consulta a cada 30 s por sessão."""
    if not supabase_configurado():
        return
    chave_ts = f"_capt_sync_ts_{hub}"
    if not forcar and time.time() - st.session_state.get(chave_ts, 0) < 30:
        return
    st.session_state[chave_ts] = time.time()
    try:
        remotos = _capt_supabase_paginado(CAPTACAO_TABELA_ACOMP, "driver_id", {"hub": hub})
        if remotos is None:
            return
        rem = {int(r["driver_id"]): r for r in remotos}
        enviar = []
        with captacao_conectar() as con:
            locais = {r["driver_id"]: dict(r) for r in
                      con.execute("SELECT * FROM acompanhamento WHERE hub=?", (hub,)).fetchall()}
            for did, r in rem.items():
                loc = locais.get(did)
                status = r.get("status")
                if status not in CAPTACAO_STATUS:
                    continue
                if loc is None or _capt_parse_iso(r.get("atualizado_em")) > _capt_parse_iso(loc["atualizado_em"]):
                    con.execute("""INSERT INTO acompanhamento(hub,driver_id,status,observacao,atualizado_em)
                        VALUES(?,?,?,?,?) ON CONFLICT(hub,driver_id) DO UPDATE SET
                        status=excluded.status, observacao=excluded.observacao,
                        atualizado_em=excluded.atualizado_em""",
                        (hub, did, status, str(r.get("observacao") or "")[:500],
                         str(r.get("atualizado_em") or agora_brasil().isoformat())))
            for did, loc in locais.items():
                r = rem.get(did)
                if r is None or _capt_parse_iso(loc["atualizado_em"]) > _capt_parse_iso(r.get("atualizado_em")):
                    enviar.append({"hub": hub, "driver_id": did, "status": loc["status"],
                                   "observacao": loc["observacao"], "atualizado_em": loc["atualizado_em"]})
        if enviar:
            captacao_espelhar_acompanhamento(enviar)
    except Exception as e:
        registrar_erro_persistencia(f"Captação: falha ao sincronizar acompanhamento: {e}")


def captacao_importar_registros(registros, espelhar=True):
    if not isinstance(registros, list):
        raise ValueError("JSON inválido: a lista de motoristas não foi encontrada.")
    if len(registros) > 10000:
        raise ValueError("Arquivo excede 10.000 registros por importação.")
    n = 0
    espelho = []
    with captacao_conectar() as con:
        for d in registros:
            if not isinstance(d, dict):
                continue
            try:
                did = int(d.get("driver_id"))
            except (TypeError, ValueError):
                continue
            nome = str(d.get("new_driver_name") or "").strip()[:180]
            if did <= 0 or not nome:
                continue
            ats = max(0, int(d.get("completed_at_count") or 0))
            clusters = captacao_clusters_unicos([str(x)[:120] for x in (d.get("clusters") or []) if isinstance(x, str)])
            onboarding = d.get("onboarding_completion_time")
            try:
                onboarding = int(onboarding) if onboarding is not None else None
            except (TypeError, ValueError):
                onboarding = None
            agora_iso = agora_brasil().isoformat()
            con.execute("""INSERT INTO drivers(driver_id,nome,ats,clusters,onboarding,atualizado_em)
                VALUES(?,?,?,?,?,?) ON CONFLICT(driver_id) DO UPDATE SET
                nome=excluded.nome, ats=excluded.ats, clusters=excluded.clusters,
                onboarding=excluded.onboarding, atualizado_em=excluded.atualizado_em""",
                (did, nome, ats, json.dumps(clusters, ensure_ascii=False), onboarding, agora_iso))
            espelho.append({"driver_id": did, "nome": nome, "ats": ats, "clusters": clusters,
                            "onboarding": onboarding, "atualizado_em": agora_iso})
            n += 1
    if espelhar and espelho and supabase_configurado():
        captacao_espelhar_drivers(espelho)
    return n


def captacao_dados_iniciais():
    with captacao_conectar() as con:
        qtd = con.execute("SELECT COUNT(*) FROM drivers").fetchone()[0]
    if qtd:
        return
    # Servidor reiniciado? Recupera do Supabase antes de recorrer à amostra embutida.
    if captacao_restaurar_drivers_supabase():
        return
    try:
        registros = json.loads(_capt_zlib.decompress(base64.b64decode(CAPTACAO_SEED)).decode("utf-8"))
        captacao_importar_registros(registros, espelhar=False)
    except Exception as exc:
        registrar_aviso("Captação", f"Falha ao carregar a amostra inicial de motoristas: {exc}", nivel="aviso")


def captacao_salvar_status(hub, driver_id, status, observacao):
    """Grava local e no Supabase. Retorna 'nuvem', 'local' (Supabase não configurado) ou 'falha'."""
    if status not in CAPTACAO_STATUS:
        raise ValueError("Status inválido")
    agora = agora_brasil().isoformat()
    obs = str(observacao).strip()[:500]
    with captacao_conectar() as con:
        con.execute("""INSERT INTO acompanhamento(hub,driver_id,status,observacao,atualizado_em)
            VALUES(?,?,?,?,?) ON CONFLICT(hub,driver_id) DO UPDATE SET
            status=excluded.status, observacao=excluded.observacao,
            atualizado_em=excluded.atualizado_em""",
            (hub, int(driver_id), status, obs, agora))
    if not supabase_configurado():
        return "local"
    ok = captacao_espelhar_acompanhamento([{"hub": hub, "driver_id": int(driver_id), "status": status,
                                            "observacao": obs, "atualizado_em": agora}])
    return "nuvem" if ok else "falha"


# =========================================================
# ATUALIZACAO SPX (somente credencial corporativa autorizada)
# =========================================================
SPX_DRIVERS_URL = "https://spx.shopee.com.br/api/driverservice/admin/own_fleet/driver/new_driver/list"


def captacao_config_api():
    """Configuracao por secrets: nunca importar cookies do navegador."""
    try:
        token = str(st.secrets.get("SPX_API_BEARER_TOKEN", "") or "").strip()
        url = str(st.secrets.get("SPX_DRIVERS_API_URL", SPX_DRIVERS_URL) or SPX_DRIVERS_URL).strip()
    except Exception:
        return "", SPX_DRIVERS_URL
    parsed = urlparse(url)
    # Nao permitir URL arbitraria que possa receber a credencial corporativa.
    if parsed.scheme != "https" or parsed.hostname != "spx.shopee.com.br" or parsed.path != "/api/driverservice/admin/own_fleet/driver/new_driver/list" or parsed.username or parsed.password:
        raise ValueError("SPX_DRIVERS_API_URL deve apontar para o endpoint oficial HTTPS de novos drivers.")
    return token, url


def captacao_consultar_spx(token, url, limite_paginas=50, tamanho=100):
    """Leitura paginada; nao solicita dados protegidos nem revela contatos."""
    if not token:
        raise ValueError("Credencial SPX_API_BEARER_TOKEN nao configurada.")
    if not 1 <= limite_paginas <= 100 or not 1 <= tamanho <= 100:
        raise ValueError("Limites de paginação invalidos.")
    cabecalhos = {
        "accept": "application/json",
        "content-type": "application/json;charset=UTF-8",
        "app": "FMS Portal",
        "authorization": f"Bearer {token}",
    }
    registros = {}
    paginas = 0
    total_remoto = None
    with requests.Session() as sessao:
        for pagina in range(1, limite_paginas+1):
            try:
                resposta = sessao.post(url, json={"pageno":pagina,"count":tamanho},
                                     headers=cabecalhos, timeout=(8, 25), allow_redirects=False)
            except requests.RequestException as exc:
                raise RuntimeError(f"Falha de conexao na pagina {pagina}: {type(exc).__name__}") from None
            if resposta.status_code in (301,302,303,307,308,401,403):
                raise RuntimeError("Acesso nao autorizado pela API do SPX. Verifique se o token oficial suporta este endpoint.")
            if resposta.status_code != 200:
                raise RuntimeError(f"API SPX respondeu HTTP {resposta.status_code} na pagina {pagina}.")
            try:
                objeto = resposta.json()
            except ValueError:
                raise RuntimeError("SPX retornou conteudo que nao e JSON.") from None
            if not isinstance(objeto,dict) or objeto.get("retcode") != 0:
                raise RuntimeError(f"SPX recusou a pagina {pagina}: {str(objeto.get('message', 'erro'))[:120] if isinstance(objeto,dict) else 'erro'}")
            dados = objeto.get("data", {})
            lista = dados.get("list") if isinstance(dados,dict) else None
            if not isinstance(lista,list):
                raise RuntimeError(f"Resposta da pagina {pagina} sem data.list.")
            if total_remoto is None:
                total_remoto = int(dados.get("total") or 0)
            paginas += 1
            for item in lista:
                if isinstance(item,dict) and item.get("driver_id"):
                    # Whitelist explicita: nao armazenar email, cpf, contato ou telefone.
                    registro = {k:item.get(k) for k in ("driver_id", "new_driver_name", "completed_at_count", "onboarding_completion_time", "clusters")}
                    registros[str(item["driver_id"])] = registro
            if not lista or len(lista) < tamanho or (total_remoto and pagina*tamanho >= total_remoto):
                break
    return list(registros.values()), paginas, total_remoto


def captacao_salvar_log_sync(hub, paginas, qtd, total):
    with captacao_conectar() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS sincronizacoes (
            hub TEXT PRIMARY KEY, atualizado_em TEXT, paginas INTEGER,
            registros INTEGER, total_remoto INTEGER)""")
        con.execute("""INSERT INTO sincronizacoes(hub,atualizado_em,paginas,registros,total_remoto)
            VALUES(?,?,?,?,?) ON CONFLICT(hub) DO UPDATE SET
            atualizado_em=excluded.atualizado_em, paginas=excluded.paginas,
            registros=excluded.registros, total_remoto=excluded.total_remoto""",
            (hub,agora_brasil().isoformat(),paginas,qtd,total))


def captacao_render_sincronizacao(hub):
    with st.expander("🔄 Sincronizar base pelo SPX (acesso corporativo)", expanded=False):
        st.caption("Conexao opcional via token Bearer corporativo aprovado para esta API. Nao cole cookies, Bash nem tokens de sessao do navegador. A consulta nao acessa numeros de telefone.")
        try:
            token,url = captacao_config_api()
        except ValueError as exc:
            st.error(str(exc))
            return
        with captacao_conectar() as con:
            con.execute("""CREATE TABLE IF NOT EXISTS sincronizacoes (
                hub TEXT PRIMARY KEY, atualizado_em TEXT, paginas INTEGER,
                registros INTEGER, total_remoto INTEGER)""")
            log_sync=con.execute("SELECT * FROM sincronizacoes WHERE hub=?", (hub,)).fetchone()
        if log_sync:
            st.caption(f"Ultima atualizacao: {log_sync['atualizado_em']} | paginas: {log_sync['paginas']} | registros consultados: {log_sync['registros']} | total remoto informado: {log_sync['total_remoto']}")
        if not token:
            st.warning("Sincronizacao desativada: falta uma credencial oficial compativel em .streamlit/secrets.toml. A importacao JSON continua funcionando.")
            with st.popover("Exemplo de configuracao"):
                st.code('SPX_API_BEARER_TOKEN = "TOKEN_CORPORATIVO_AUTORIZADO"',language="toml")
                st.caption("Esse e apenas o formato da configuracao; o SPX pode nao oferecer Bearer para esta API. Nao use cookies ou tokens copiados do navegador.")
            return
        max_paginas = st.number_input("Maximo de paginas nesta sincronizacao", min_value=1, max_value=100, value=50, step=1, key=f"capt_paginas_{hub}")
        if st.button("🔄 Buscar motoristas agora", type="primary", key=f"capt_sync_{hub}"):
            try:
                with st.spinner("Consultando somente a lista autorizada de novos motoristas..."):
                    registros, paginas, total = captacao_consultar_spx(token,url,limite_paginas=int(max_paginas))
                    if not registros:
                        st.warning("API respondeu sem motoristas. Nenhum dado local foi alterado.")
                        return
                    quantidade = captacao_importar_registros(registros)
                    captacao_salvar_log_sync(hub,paginas,len(registros),total)
                st.success(f"Sincronizacao concluida: {len(registros)} IDs unicos em {paginas} pagina(s). {quantidade} registros processados; acompanhamento preservado.")
                st.rerun()
            except Exception as exc:
                st.error(f"Nao foi possivel sincronizar: {exc}")


def render_captacao_drivers(hub):
    st.subheader(f"🎯 Captação de Drivers — {hub}")
    st.caption("Listagem do SPX importada de JSON autorizado. Telefones e dados protegidos não são armazenados nem consultados por esta aba.")
    try:
        captacao_dados_iniciais()
    except Exception as exc:
        st.error(f"Não foi possível abrir a base de captação: {exc}")
        return

    captacao_sincronizar_acompanhamento(hub)
    captacao_render_sincronizacao(hub)

    with st.expander("📥 Atualizar a base de motoristas (JSON do SPX)"):
        st.info("No momento, a atualização é por importação manual de JSON. A integração automática exige acesso oficial/autorizado à API, sem copiar cookies de navegador.")
        arquivos = st.file_uploader("Arquivos JSON ou TXT da resposta new_driver/list", type=["json", "txt"], accept_multiple_files=True, key=f"capt_upload_{hub}")
        if st.button("Importar registros", key=f"capt_import_{hub}", disabled=not arquivos):
            try:
                total = 0
                for f in arquivos:
                    if f.size > 8*1024*1024:
                        raise ValueError("Cada arquivo deve ter no máximo 8 MB.")
                    payload = json.loads(f.getvalue().decode("utf-8-sig"))
                    lista = payload.get("data", {}).get("list") if isinstance(payload, dict) else None
                    if not isinstance(lista, list):
                        raise ValueError(f"{f.name}: formato inesperado, faltou data.list")
                    total += captacao_importar_registros(lista)
                st.success(f"{total} registros processados. Duplicados foram atualizados por ID; status de captação preservado.")
                st.rerun()
            except Exception as exc:
                st.error(f"Falha na importação: {exc}")

    with captacao_conectar() as con:
        rows = con.execute("""SELECT d.driver_id,d.nome,d.ats,d.clusters,d.onboarding,
            COALESCE(a.status,'Não contatado') AS status, COALESCE(a.observacao,'') AS observacao
            FROM drivers d LEFT JOIN acompanhamento a ON a.driver_id=d.driver_id AND a.hub=?
            ORDER BY d.nome""", (hub,)).fetchall()
    registros = [dict(r) for r in rows]
    for r in registros:
        r["clusters_lista"] = captacao_clusters_unicos(json.loads(r.pop("clusters") or "[]"))
    total = len(registros)
    col1,col2,col3,col4 = st.columns(4)
    col1.metric("Motoristas na base", total)
    col2.metric("Com ATs", sum(r["ats"]>0 for r in registros))
    col3.metric("Sem ATs", sum(r["ats"]==0 for r in registros))
    col4.metric("Captados neste hub", sum(r["status"]=="Captado" for r in registros))
    if not registros:
        st.warning("Nenhum motorista importado.")
        return

    # Dicionário global: cada cluster aparece uma só vez na escolha.
    nomes_cluster = {}
    for r in registros:
        for nome in r["clusters_lista"]:
            chave = captacao_chave_cluster(nome)
            if chave and chave != "all":
                nomes_cluster.setdefault(chave, nome)
    clusters = sorted(nomes_cluster.values(), key=lambda x: normalizar_nome(x))
    c1,c2,c3,c4 = st.columns([2,2,1.2,1.5])
    with c1:
        busca = st.text_input("Buscar motorista ou ID", key=f"capt_busca_{hub}")
    with c2:
        clusters_escolhidos = st.multiselect(
            "Escolha os clusters", clusters,
            placeholder="Selecione um ou mais clusters",
            key=f"capt_clusters_multiplos_v3_{hub}"
        )
    with c3:
        filtro_ats = st.selectbox("ATs", ["Todas", "0 ATs", "1+ ATs"], key=f"capt_ats_{hub}")
    with c4:
        filtro_status = st.selectbox("Status", ["Todos"]+CAPTACAO_STATUS, key=f"capt_status_{hub}")
    filtro_prior = st.checkbox("Somente clusters prioritários (histórico de reutilização)", key=f"capt_prior_{hub}")
    filtro_clusters_chaves = {captacao_chave_cluster(c) for c in clusters_escolhidos}
    prioritarios_chaves = {captacao_chave_cluster(c) for c in CAPTACAO_PRIORITARIOS}

    filtrados=[]
    for r in registros:
        if busca and normalizar_nome(busca) not in normalizar_nome(r["nome"]) and busca.strip() not in str(r["driver_id"]):
            continue
        chaves_motorista = {captacao_chave_cluster(c) for c in r["clusters_lista"]}
        if filtro_clusters_chaves and not (filtro_clusters_chaves & chaves_motorista or "all" in chaves_motorista):
            continue
        if filtro_ats == "0 ATs" and r["ats"] != 0:
            continue
        if filtro_ats == "1+ ATs" and r["ats"] == 0:
            continue
        if filtro_status != "Todos" and r["status"] != filtro_status:
            continue
        if filtro_prior and not (prioritarios_chaves & chaves_motorista or "all" in chaves_motorista):
            continue
        filtrados.append(r)
    st.caption(f"{len(filtrados)} motorista(s) encontrados. Você pode selecionar vários clusters; será exibido quem atende pelo menos um deles. 'ALL' indica cobertura geral.")
    if not filtrados:
        st.info("Nenhum motorista corresponde aos filtros.")
        return
    visiveis = [{"ID": r["driver_id"],"Motorista":r["nome"],"ATs concluídas":r["ats"],"Clusters":" | ".join(r["clusters_lista"]),"Status":r["status"],"Observações":r["observacao"]} for r in filtrados]
    st.dataframe(visiveis, use_container_width=True, hide_index=True, height=380)
    dados_csv = StringIO()
    gravador = csv.DictWriter(dados_csv, fieldnames=list(visiveis[0]), delimiter=";")
    gravador.writeheader()
    gravador.writerows(visiveis)
    st.download_button("📥 Exportar resultado CSV", data="\ufeff"+dados_csv.getvalue(), file_name=f"captacao_{hub}.csv", mime="text/csv", key=f"capt_csv_{hub}")

    st.markdown("#### Atualizar acompanhamento")
    id_lookup = {f"{r['nome']} — ID {r['driver_id']}":r for r in filtrados}
    escolhido = st.selectbox("Selecione o motorista", list(id_lookup), key=f"capt_selecionar_{hub}")
    driver = id_lookup[escolhido]
    with st.form(f"capt_form_{hub}_{driver['driver_id']}"):
        status = st.selectbox("Status da captação", CAPTACAO_STATUS, index=CAPTACAO_STATUS.index(driver["status"]) if driver["status"] in CAPTACAO_STATUS else 0)
        observacao = st.text_area("Observação operacional (não inclua telefone, CPF ou outros dados pessoais)", value=driver["observacao"], max_chars=500)
        if st.form_submit_button("💾 Salvar acompanhamento", type="primary"):
            resultado = captacao_salvar_status(hub,driver["driver_id"],status,observacao)
            if resultado == "nuvem":
                st.toast("Acompanhamento salvo na nuvem.", icon="✅")
            elif resultado == "local":
                st.toast("Salvo só neste servidor (Supabase não configurado).", icon="⚠️")
            else:
                st.toast("Salvo só neste servidor: falha ao gravar no Supabase (veja os avisos).", icon="❌")
            st.rerun()
    st.info("Para obter o telefone, abra o cadastro individual no SPX e utilize a visualização autorizada. Nenhum número é coletado em lote nesta versão.")
    st.caption("Armazenamento: SQLite local (cache rápido) espelhado no Supabase (tabelas captacao_drivers e captacao_acompanhamento)." if supabase_configurado() else "⚠️ Supabase não configurado: os registros ficam só no SQLite local e são perdidos quando o servidor reinicia.")


# =========================================================
# ROTEAMENTO FINAL
# =========================================================
if st.session_state.tela == "home":
    render_home()
elif st.session_state.tela == "admin":
    render_admin_usuarios()
elif st.session_state.tela == "config":
    render_header(titulo="Configurações", subtitulo="Configurações gerais do sistema.")
    st.info("Use a barra lateral para alternar entre tema claro e tema escuro.")
elif st.session_state.tela == "consolidado":
    if usuario_pode_ver_consolidado():
        render_consolidado()
    else:
        st.error("Seu perfil não possui acesso ao consolidado.")
else:
    hub_atual = st.session_state.get("hub", "LPE-12")

    if not usuario_pode_acessar_hub(hub_atual):
        render_acesso_negado(hub_atual)
        st.stop()

    # Recarrega do Supabase ao entrar/trocar de hub para buscar atualizações de outros analistas.
    if st.session_state.get("_ultimo_hub_recarregado") != hub_atual:
        carregar_hub_supabase(hub_atual, atualizar_widgets=True)
        st.session_state["_ultimo_hub_recarregado"] = hub_atual

    # Fechamento automático no fim do dia, sem interferir na navegação.
    auto_salvar_fechamento_driver(hub_atual, limite_ofensor=95.0)

    render_header(
        titulo=f"Dashboard {hub_atual}",
        subtitulo=f"Performance operacional em tempo real do hub {hub_atual}."
    )

    mostrar_alerta_persistencia(hub_atual)

    # Enquanto esta sessão do navegador estiver aberta, verifica a agenda a cada minuto.
    render_motor_atualizacao_automatica(hub_atual)

    aba_dashboard, aba_ranking, aba_inteligencia, aba_aceite, aba_captacao, aba_ocorrencias, aba_config = st.tabs([
        "📊 Dashboard",
        "🏆 Ranking",
        "📈 Inteligência",
        "📲 Aceite de Rotas",
        "🎯 Captação",
        "📋 Ocorrências",
        "⚙️ Configuração"
    ])

    with aba_dashboard:
        render_dashboard_hub(hub_atual)

    with aba_ranking:
        render_ranking_hub(hub_atual)

    with aba_inteligencia:
        render_inteligencia_operacional(hub_atual)

    with aba_aceite:
        render_aceite_rotas(hub_atual)

    with aba_captacao:
        render_captacao_drivers(hub_atual)

    with aba_ocorrencias:
        try:
            from ocorrencias_integracao import render_ocorrencias
            render_ocorrencias(hub_atual, get_supabase, usuario_pode_acessar_hub)
        except Exception as erro_ocorrencias:
            st.error("A aba de Ocorrências encontrou um erro. As demais funções do dashboard continuam disponíveis.")
            st.exception(erro_ocorrencias)

    with aba_config:
        render_configuracao_hub(hub_atual)
