"""Regressao do disparo do digest diario.

MEDIDO em producao: o digest NUNCA foi enviado. A prova esta na tabela
metadados do jobs.db de producao -- tem heartbeat_ultimo_dia_* das duas
chaves, atualizadas, e nenhum digest_ultimo_dia_*. O heartbeat e disparado
na linha anterior ao digest, no mesmo ciclo: se ele chega e o digest nao, a
diferenca esta na condicao de horario. Resultado real: 408 vagas presas na
fila, acumulando desde que o recurso existe.

Eram duas causas somadas:
  1. a condicao exigia que o ciclo TERMINASSE dentro de uma janela de 1
     hora, mas o cron so COMECA na hora certa e o ciclo dura ~80 min;
  2. a rede de seguranca ("se pular um dia, manda no ciclo seguinte")
     exigia um envio anterior registrado -- e nunca houve o primeiro.

Nenhum teste cobria o disparo, so o conteudo do digest. Por isso o recurso
passou a vida inteira sem nunca funcionar.
"""

from datetime import datetime, timezone

import pytest

import main
from core.perfis import PERFIL_BR


class _RelogioFalso:
    """Substitui datetime dentro de main so pra fixar o instante em que o
    ciclo termina -- e esse instante, nao o do agendamento, que a regra le."""

    def __init__(self, instante):
        self._instante = instante

    def now(self, tz=None):
        return self._instante


@pytest.fixture
def cenario(monkeypatch):
    estado = {"enviadas": [], "metadados": {}, "marcou_enviado": [], "envio_ok": True}

    def enviar_digest(vagas, rotulo):
        estado["enviadas"].append((rotulo, list(vagas)))
        return estado["envio_ok"]

    monkeypatch.setattr(main, "enviar_digest", enviar_digest)
    monkeypatch.setattr(main, "obter_metadado", lambda c: estado["metadados"].get(c))
    monkeypatch.setattr(main, "definir_metadado", lambda c, v: estado["metadados"].__setitem__(c, v))
    monkeypatch.setattr(main, "marcar_digest_enviado", lambda p: estado["marcou_enviado"].append(p))
    # Fixa a hora nos testes de LOGICA pra eles nao quebrarem quando o
    # valor real de DIGEST_HORA_UTC mudar (o horario de entrega e escolha
    # da usuaria, nao regra do codigo). O valor real tem teste proprio, no
    # fim do arquivo.
    monkeypatch.setattr(main, "DIGEST_HORA_UTC", 0)
    monkeypatch.setattr(main, "obter_vagas_pendentes_digest",
                        lambda p: [("Analista de Dados", "Empresa", "https://x/1", 6, 0)])
    return estado


def _rodar(monkeypatch, hora_utc, dia=18):
    instante = datetime(2026, 8, dia, hora_utc, 39, tzinfo=timezone.utc)
    monkeypatch.setattr(main, "datetime", _RelogioFalso(instante))
    main._enviar_digest_diario(PERFIL_BR)


def test_envia_mesmo_o_ciclo_terminando_fora_da_hora_exata(cenario, monkeypatch):
    """O caso real que estava quebrado: cron das 00:00 UTC, ciclo de ~80
    min, funcao rodando 01:39. A condicao antiga (hora == 0) barrava."""
    _rodar(monkeypatch, hora_utc=1)
    assert len(cenario["enviadas"]) == 1
    assert cenario["marcou_enviado"] == ["brasil"]
    assert cenario["metadados"]["digest_ultimo_dia_brasil"] == "2026-08-18"


@pytest.mark.parametrize("hora", [0, 1, 2, 5, 11, 17, 23])
def test_envia_no_primeiro_ciclo_do_dia_qualquer_que_seja_a_hora(cenario, monkeypatch, hora):
    """Com DIGEST_HORA_UTC = 0, todo ciclo do dia esta "depois da hora" --
    entao vale o primeiro que rodar, sem depender de o Actions atrasar."""
    _rodar(monkeypatch, hora_utc=hora)
    assert len(cenario["enviadas"]) == 1


def test_nao_envia_duas_vezes_no_mesmo_dia(cenario, monkeypatch):
    _rodar(monkeypatch, hora_utc=1)
    _rodar(monkeypatch, hora_utc=4)
    _rodar(monkeypatch, hora_utc=7)
    assert len(cenario["enviadas"]) == 1


def test_volta_a_enviar_no_dia_seguinte(cenario, monkeypatch):
    _rodar(monkeypatch, hora_utc=1, dia=18)
    _rodar(monkeypatch, hora_utc=1, dia=19)
    assert len(cenario["enviadas"]) == 2


def test_sem_envio_anterior_registrado_ainda_assim_envia(cenario, monkeypatch):
    """A rede de seguranca antiga exigia ultimo_envio nao-nulo, entao
    dependia exatamente do que deveria consertar. Fila vazia de metadado
    (o estado real da producao) nao pode mais impedir o envio."""
    assert cenario["metadados"] == {}
    _rodar(monkeypatch, hora_utc=2)
    assert len(cenario["enviadas"]) == 1


def test_falha_de_envio_nao_marca_como_enviado(cenario, monkeypatch):
    """Preferir duplicar a perder vaga: se o Telegram falhar, a fila fica
    intacta e tenta de novo no ciclo seguinte."""
    cenario["envio_ok"] = False
    _rodar(monkeypatch, hora_utc=1)
    assert cenario["marcou_enviado"] == []
    assert "digest_ultimo_dia_brasil" not in cenario["metadados"]


def test_fila_vazia_marca_o_dia_sem_mandar_mensagem(cenario, monkeypatch):
    monkeypatch.setattr(main, "obter_vagas_pendentes_digest", lambda p: [])
    _rodar(monkeypatch, hora_utc=1)
    assert cenario["enviadas"] == []
    assert cenario["metadados"]["digest_ultimo_dia_brasil"] == "2026-08-18"


def test_respeita_hora_configurada_quando_nao_e_zero(cenario, monkeypatch):
    """Se DIGEST_HORA_UTC for 21, ciclo que termina as 20h ainda nao envia;
    o primeiro depois das 21h envia.

    O metadado de ONTEM e parte do cenario desde 03/12/2026: a regra de
    hora vale em DIA NORMAL. Sem envio anterior nenhum, a rede de 24h
    (no fim deste arquivo) manda fora de hora de proposito — fila presa
    por falta de primeiro envio ja custou 408 vagas uma vez."""
    cenario["metadados"]["digest_ultimo_dia_brasil"] = "2026-08-17"
    monkeypatch.setattr(main, "DIGEST_HORA_UTC", 21)
    _rodar(monkeypatch, hora_utc=20)
    assert cenario["enviadas"] == []
    _rodar(monkeypatch, hora_utc=22)
    assert len(cenario["enviadas"]) == 1


def test_hora_configurada_entrega_de_manha_e_nao_de_madrugada(cenario, monkeypatch):
    """Usa o valor REAL de DIGEST_HORA_UTC, nao um fixado no teste.

    A escolha da usuaria foi receber de manha. Com cron de 3 em 3 horas e
    ciclo de ~80 min, isso quer dizer: ciclo terminando ~04h UTC (01h da
    madrugada em Brasilia) NAO manda; ciclo terminando ~10h UTC (07h20 em
    Brasilia) manda."""
    from core.config import DIGEST_HORA_UTC

    monkeypatch.setattr(main, "DIGEST_HORA_UTC", DIGEST_HORA_UTC)
    # Dia normal: digest de ontem entregue. (Ver nota no teste acima.)
    cenario["metadados"]["digest_ultimo_dia_brasil"] = "2026-08-17"

    _rodar(monkeypatch, hora_utc=4)   # 01h da manha em Brasilia
    assert cenario["enviadas"] == [], "digest nao pode chegar de madrugada"

    _rodar(monkeypatch, hora_utc=10)  # 07h20 da manha em Brasilia
    assert len(cenario["enviadas"]) == 1, "digest tem que chegar de manha"


# ------------------------------------------------- ALERTA DE SAUDE

@pytest.mark.parametrize("com_problema, total, esperado", [
    # 2 fontes: o caso que motivou a mudanca. Perfil Internacional ficou
    # assim quando o Indeed foi desligado, e o WeWorkRemotely e pequeno o
    # bastante pra voltar vazio num dia fraco.
    (0, 2, False),
    (1, 2, False),   # antes disparava aqui -- alerta falso
    (2, 2, True),    # as duas cairam: e problema de verdade
    # 3 fontes (perfil Brasil num ciclo normal): comportamento inalterado.
    (1, 3, False),
    (2, 3, True),
    (3, 3, True),
    # 7 fontes (Brasil no ciclo que roda as de baixa frequencia).
    (3, 7, False),
    (4, 7, True),
    # numero par maior: fica um pouco mais exigente, de proposito.
    (4, 8, False),
    (5, 8, True),
    # nenhuma fonte no ciclo: nao ha o que alertar.
    (0, 0, False),
])
def test_alerta_de_saude_exige_maioria_estrita(com_problema, total, esperado):
    """Alerta que dispara sem motivo deixa de ser lido -- e ai nao serve nem
    quando o problema e real."""
    assert main._deve_alertar_saude(com_problema, total) is esperado


# --------------------------------------------- RODIZIO DE TERMOS DE BUSCA

class _PerfilFalso:
    def __init__(self, termos, por_ciclo, prioritarios=()):
        self.chave = "teste"
        self.termos_busca = list(termos)
        self.termos_por_ciclo = por_ciclo
        self.termos_prioritarios = list(prioritarios)


@pytest.fixture
def metadados(monkeypatch):
    estado = {}
    monkeypatch.setattr(main, "obter_metadado", lambda c: estado.get(c))
    monkeypatch.setattr(main, "definir_metadado", lambda c, v: estado.__setitem__(c, v))
    return estado


def test_prioritarios_entram_em_todo_ciclo(metadados):
    """MEDIDO: uma vaga real ("Analista de Dados", Recife) nunca foi buscada
    porque o termo so passava a cada 13 horas no rodizio alfabetico."""
    perfil = _PerfilFalso(list("abcdefghij") + ["ALVO"], por_ciclo=3, prioritarios=["ALVO"])
    for _ in range(6):
        assert "ALVO" in main._proximo_bloco_termos(perfil)


def test_prioritario_nao_ocupa_vaga_do_rodizio(metadados):
    perfil = _PerfilFalso(list("abcdef") + ["ALVO"], por_ciclo=3, prioritarios=["ALVO"])
    bloco = main._proximo_bloco_termos(perfil)
    assert len(bloco) == 4                 # 1 prioritario + 3 do rodizio
    assert bloco[0] == "ALVO"
    assert set(bloco[1:]).issubset(set("abcdef"))


def test_rodizio_cobre_todos_os_termos_nao_prioritarios(metadados):
    perfil = _PerfilFalso(list("abcdefghi") + ["ALVO"], por_ciclo=3, prioritarios=["ALVO"])
    vistos = set()
    for _ in range(3):
        vistos.update(main._proximo_bloco_termos(perfil))
    assert vistos == set("abcdefghi") | {"ALVO"}


def test_prioritario_nao_e_repetido_no_rodizio(metadados):
    """Termo prioritario sai do conjunto que rotaciona -- senao ele apareceria
    duas vezes no mesmo ciclo, gastando busca a toa."""
    perfil = _PerfilFalso(["a", "ALVO", "b", "c"], por_ciclo=3, prioritarios=["ALVO"])
    bloco = main._proximo_bloco_termos(perfil)
    assert bloco.count("ALVO") == 1


def test_sem_prioritarios_o_comportamento_e_o_de_antes(metadados):
    """Perfil internacional nao usa prioritarios: rodizio puro."""
    perfil = _PerfilFalso(list("abcdef"), por_ciclo=2)
    assert main._proximo_bloco_termos(perfil) == ["a", "b"]
    assert main._proximo_bloco_termos(perfil) == ["c", "d"]
    assert main._proximo_bloco_termos(perfil) == ["e", "f"]
    assert main._proximo_bloco_termos(perfil) == ["a", "b"]


def test_prioritario_fora_da_lista_de_busca_e_ignorado(metadados):
    perfil = _PerfilFalso(["a", "b"], por_ciclo=1, prioritarios=["NAO_EXISTE"])
    assert main._proximo_bloco_termos(perfil) == ["a"]


def test_todos_prioritarios_e_nenhum_rodizio(metadados):
    perfil = _PerfilFalso(["a", "b"], por_ciclo=3, prioritarios=["a", "b"])
    assert main._proximo_bloco_termos(perfil) == ["a", "b"]


# ---- o que decide chegar na hora ou esperar o resumo (10/09/2026) ----

def test_a_vaga_da_olx_chega_na_hora_e_nao_no_digest():
    """REGRESSÃO com nome e sobrenome. Em 09/09 esta vaga foi encontrada, foi
    aprovada, foi notificada — e a usuária não viu, porque tirou nota 6 contra
    um limiar de 7 e caiu no resumo da manhã seguinte.

    O caso é real: Grupo OLX, via Gupy, remota. A Gupy não declara localização
    de vaga remota, então `local` vem "Não informado" e o score desconta o
    ponto de "mercado não confirmado" — foi esse único ponto que a separou do
    alerta imediato.

    Este teste pina a decisão de baixar o limiar pra 4 num caso concreto, e não
    no número solto: se alguém devolver o limiar pra 7, é esta vaga que quebra,
    com o nome dela no output.
    """
    from core.config import LIMIAR_DIGEST_IMEDIATO
    from core.job import Job
    from core.perfis import PERFIL_BR

    vaga = Job(
        titulo="Analista de Dados Pleno (Vaga Afirmativa para Pessoas Com Deficiência)",
        empresa="Grupo OLX",
        local="Não informado",
        link="https://vemsergrupoolx.gupy.io/job/eyJqb2JJZCI6MTI0MTQ3MTAsInNvdXJjZSI6Imd1cHlfcG9ydGFsIn0=",
        site="Gupy",
        publicado_em="2026-09-09",
        modalidade="Remoto",
    )
    assert vaga.combina_com(PERFIL_BR.regras), "a vaga tem que continuar sendo aprovada"
    assert vaga.pontuar_relevancia(PERFIL_BR.regras) == 6, (
        "se a nota mudou, a decisão de limiar foi tomada com outro número"
    )
    assert vaga.pontuar_relevancia(PERFIL_BR.regras) >= LIMIAR_DIGEST_IMEDIATO, (
        "vaga de Analista de Dados Pleno remota no Brasil tem que chegar na hora"
    )


def test_ruido_de_nota_baixa_continua_no_digest():
    """O outro lado: baixar o limiar não pode ser o mesmo que desligar o digest.
    Vaga sênior fora do alvo continua agrupada."""
    from core.config import LIMIAR_DIGEST_IMEDIATO
    from core.job import Job
    from core.perfis import PERFIL_BR

    vaga = Job(
        titulo="Senior Data Analyst - B2B",
        empresa="X",
        local="Barcelona, Catalonia, Spain",
        link="x",
        site="LinkedIn",
        publicado_em="2026-09-09",
        modalidade="Remoto",
    )
    assert vaga.pontuar_relevancia(PERFIL_BR.regras) < LIMIAR_DIGEST_IMEDIATO


# --------------------------------------------------------------------------
# A REDE DE 24H (03/12/2026)
#
# MEDIDO em producao: digest parado 3 dias, 26 vagas presas, metadado em
# 2026-11-30. Causa: o GitHub Actions passou a disparar o agendamento ~1x
# por dia em vez de 8, e os unicos ciclos de 01, 02 e 03/12 terminaram as
# 05:26, 01:02 e 01:31 UTC — todos antes de DIGEST_HORA_UTC = 9.
#
# A regra de hora continua valendo em dia normal (a usuaria escolheu receber
# de manha). O que muda: dia PULADO nao espera mais a hora certa voltar.
# --------------------------------------------------------------------------

def _rodar_com_hora_real(cenario, monkeypatch, hora_utc, dia, ultimo):
    from core.config import DIGEST_HORA_UTC as HORA_REAL

    monkeypatch.setattr(main, "DIGEST_HORA_UTC", HORA_REAL)
    if ultimo is not None:
        cenario["metadados"]["digest_ultimo_dia_brasil"] = ultimo
    _rodar(monkeypatch, hora_utc=hora_utc, dia=dia)


def test_dia_pulado_manda_mesmo_de_madrugada(cenario, monkeypatch):
    """O caso real de 03/12: ultimo envio em 30/11, unico ciclo do dia
    terminando 01h UTC. Antes ficava preso; agora sai."""
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=1, dia=20, ultimo="2026-08-18")
    assert len(cenario["enviadas"]) == 1
    assert cenario["metadados"]["digest_ultimo_dia_brasil"] == "2026-08-20"


def test_dia_normal_continua_esperando_a_manha(cenario, monkeypatch):
    """A escolha da usuaria segue de pe: enviou ontem, hoje de madrugada
    ainda NAO manda — espera a hora configurada."""
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=1, dia=19, ultimo="2026-08-18")
    assert cenario["enviadas"] == []


def test_dia_normal_manda_quando_chega_a_hora(cenario, monkeypatch):
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=1, dia=19, ultimo="2026-08-18")
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=10, dia=19, ultimo=None)
    assert len(cenario["enviadas"]) == 1


def test_nunca_enviou_conta_como_dia_pulado(cenario, monkeypatch):
    """Era este o buraco da versao anterior: a rede exigia envio anterior,
    entao dependia exatamente daquilo que deveria consertar. 408 vagas
    ficaram presas por causa disso."""
    assert cenario["metadados"] == {}
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=2, dia=18, ultimo=None)
    assert len(cenario["enviadas"]) == 1


def test_metadado_ilegivel_nao_prende_a_fila(cenario, monkeypatch):
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=2, dia=18, ultimo="banana")
    assert len(cenario["enviadas"]) == 1


def test_a_rede_nao_dispara_duas_vezes_no_mesmo_dia(cenario, monkeypatch):
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=1, dia=20, ultimo="2026-08-18")
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=3, dia=20, ultimo=None)
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=11, dia=20, ultimo=None)
    assert len(cenario["enviadas"]) == 1


@pytest.mark.parametrize("ultimo,espera_envio", [
    ("2026-08-17", True),    # anteontem — pulou um dia
    ("2026-08-16", True),    # mais velho ainda
    ("2026-08-18", False),   # ontem — dia normal, espera a manha
])
def test_a_fronteira_e_ontem(cenario, monkeypatch, ultimo, espera_envio):
    """Ontem NAO e dia pulado; anteontem e. A fronteira importa: errar pra
    um lado manda digest de madrugada todo dia, errar pro outro mantem a
    fila presa."""
    _rodar_com_hora_real(cenario, monkeypatch, hora_utc=1, dia=19, ultimo=ultimo)
    assert bool(cenario["enviadas"]) is espera_envio
