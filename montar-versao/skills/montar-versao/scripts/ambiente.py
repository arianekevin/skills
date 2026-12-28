import datetime, http.client, json, os, urllib.error, urllib.parse, urllib.request

import tracker_engage as engage

URL_PADRAO = "https://teamcity.nectarcrm.com.br"
ARQUIVO_DE_CREDENCIAIS = "~/.config/ndesk-teamcity.env"
BUILDS_DE_TESTE = {
    "nectarcrm": "NectarCrm_Qa_DeployToQa2OnDocker",
    "nectar-reloaded": "NectarReloaded_Dev_DockerBuildAndDeployReloadedProjetoVueJs",
    "sparknectarbi": "NectarBiService_DockerImage",
    "automation-flow": "AutomationService_DockerImage",
    "nectar-ai": "Resources_NectarAi_Pipeline",
    "talk": "Talk_TalkApi_Build",
    "talk-extension": "Talk_Talk_BuildTalkExtension",
    "whatsapp-extension": "WhatsappVeuLib_Build",
}
PARAMETROS_DE_DESTINO = ("ambiente", "deploy.ambiente")
PARAMETROS_DE_IMAGEM = ("versao", "env.IMAGE_TAG")
DESTINOS_DE_TESTE = ("", "auto", "alpha")
TAG_QUE_NAO_FOI_PARA_TESTE = "alpha não atualizada"
BUILDS_LIDAS = 100
CAMPOS = ("build(id,number,branchName,state,status,statusText,finishDate,canceledInfo(text),"
          "properties(property(name,value)),revisions(revision(version)))")


class NaoConferido(Exception):
    pass


def credenciais():
    arquivo = os.path.expanduser(os.environ.get("TEAMCITY_ENV", ARQUIVO_DE_CREDENCIAIS))
    token = os.environ.get("TEAMCITY_TOKEN") or engage.ler_credenciais_de(arquivo).get("TEAMCITY_RUN_TOKEN")
    if not token:
        raise NaoConferido(f"sem TEAMCITY_TOKEN no ambiente nem TEAMCITY_RUN_TOKEN em {arquivo}")
    return (os.environ.get("TEAMCITY_URL") or URL_PADRAO).rstrip("/"), token


def ler(caminho, **params):
    url, token = credenciais()
    try:
        pedido = urllib.request.Request(f"{url}/app/rest/{caminho}?{urllib.parse.urlencode(params)}",
                                        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(pedido, timeout=60) as resposta:
            return json.loads(resposta.read())
    except urllib.error.HTTPError as e:
        e.close()
        raise NaoConferido(f"TeamCity respondeu HTTP {e.code}") from None
    except urllib.error.URLError as e:
        raise NaoConferido(f"TeamCity não respondeu ({e.reason})") from None
    except (OSError, http.client.HTTPException):
        raise NaoConferido("TeamCity não respondeu") from None
    except ValueError:
        raise NaoConferido("TeamCity devolveu uma resposta que não dá para ler") from None


def parametro(build, nomes):
    propriedades = (build.get("properties") or {}).get("property") or []
    return next((p["value"] for p in propriedades if p["name"] in nomes and p.get("value")), "")


def foi_para_teste(build, ramo, prefixo_de_tag):
    if parametro(build, PARAMETROS_DE_DESTINO) not in (*DESTINOS_DE_TESTE, ramo):
        return False
    nome = (build.get("branchName") or "").removeprefix("refs/heads/").removeprefix("refs/tags/")
    if nome == ramo:
        return True
    return bool(prefixo_de_tag) and nome.startswith(prefixo_de_tag) \
        and TAG_QUE_NAO_FOI_PARA_TESTE not in (build.get("statusText") or "")


def listar(tipo, ramo, prefixo_de_tag, filtro):
    ramos = "default:any" if prefixo_de_tag else f"name:{ramo}"
    localizador = f"buildType:(id:{tipo}),branch:({ramos}),defaultFilter:false,personal:false,{filtro},count:{BUILDS_LIDAS}"
    builds = ler("builds", locator=localizador, fields=CAMPOS).get("build") or []
    return [b for b in builds if foi_para_teste(b, ramo, prefixo_de_tag)]


def no_ar(tipo, ramo, prefixo_de_tag=None):
    publicadas = listar(tipo, ramo, prefixo_de_tag, "state:finished,status:SUCCESS")
    if not publicadas:
        raise NaoConferido(f"nenhuma build com sucesso de {ramo} em {tipo}")
    atual = max(publicadas, key=lambda b: b["finishDate"])
    imagem = parametro(atual, PARAMETROS_DE_IMAGEM)
    if imagem:
        raise NaoConferido(f"a build {atual['number']} publicou a imagem {imagem}, não a ponta de {ramo}")
    ultima = next(iter(listar(tipo, ramo, prefixo_de_tag, "state:any,canceled:any,failedToStart:any")), atual)
    return atual, ultima


def revisoes(build):
    return [r["version"] for r in (build.get("revisions") or {}).get("revision") or []]


def quando(build):
    if not build.get("finishDate"):
        return ""
    return f"{datetime.datetime.strptime(build['finishDate'], '%Y%m%dT%H%M%S%z'):%d/%m %H:%M}"


def nome(build):
    return f"build {build.get('number') or build['id']}"


def situacao(build):
    if build["state"] != "finished":
        return f"{nome(build)} {'rodando' if build['state'] == 'running' else 'na fila'}"
    if build.get("canceledInfo") is not None:
        return f"{nome(build)} cancelada em {quando(build)}"
    if build.get("status") == "SUCCESS":
        return f"{nome(build)} com sucesso em {quando(build)}"
    return f"{nome(build)} falhou em {quando(build)}: {(build.get('statusText') or 'sem motivo')[:120]}"
