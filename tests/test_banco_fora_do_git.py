"""O banco NAO pode voltar pro git.

ETAPA 2 (03/12/2026). data/jobs.db era versionado, e isso custava duas
coisas medidas:

  · o historico de busca da usuaria morava num repositorio PUBLICO;
  · rodada local perdia registro -- `git checkout -- .` devolvia o banco ao
    estado commitado, e vaga ja avisada voltava a ser inedita. O log mostra
    o Indeed Intl gravando 3, 5 e 5 vagas novas em rodadas na maquina dela;
    nenhuma sobreviveu.

Agora ele vive no cache do Actions. Este teste existe porque "voltar pro
git" e o tipo de coisa que acontece sem ninguem decidir: um `git add -A`
distraido basta. E ai nao quebra nada -- so volta a publicar o historico.
"""
import os
import subprocess

import pytest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _git(*args):
    return subprocess.run(["git", "-C", RAIZ, *args],
                          capture_output=True, text=True, timeout=30)


def _tem_git():
    if not os.path.isdir(os.path.join(RAIZ, ".git")):
        return False
    try:
        return _git("rev-parse", "--git-dir").returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


pytestmark = pytest.mark.skipif(not _tem_git(), reason="fora de um clone git")


def test_o_banco_nao_esta_versionado():
    rastreados = _git("ls-files", "data/jobs.db").stdout.strip()
    assert rastreados == "", (
        "data/jobs.db voltou a ser versionado. Isso republica o historico de "
        "busca num repositorio publico. Tire com: git rm --cached data/jobs.db"
    )


def test_o_gitignore_cobre_o_banco():
    resultado = _git("check-ignore", "-q", "data/jobs.db")
    assert resultado.returncode == 0, (
        ".gitignore nao esta mais ignorando data/jobs.db — sem isso, o "
        "proximo 'git add -A' devolve o banco pro repositorio."
    )


def test_nenhum_outro_banco_escapou():
    """Qualquer .db versionado e o mesmo problema com outro nome."""
    rastreados = [l for l in _git("ls-files").stdout.splitlines()
                  if l.endswith(".db")]
    assert rastreados == [], f"bancos versionados: {rastreados}"
