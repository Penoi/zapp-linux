# Zapp

WhatsApp leve para Linux, com ícone na bandeja do sistema.

O Zapp abre o WhatsApp Web numa janela própria, fora do navegador. Quando você fecha a
janela, ele continua na bandeja e reabre na hora. Pode avisar de mensagens novas mesmo
com a janela fechada, gastando quase nada de processador.

## Recursos

- **Ícone na bandeja:** clique para abrir ou esconder; botão direito para o menu.
- **Abre rápido:** a janela carrega em segundo plano quando o Zapp inicia.
- **Leve:** com as notificações conectadas, o WhatsApp fica congelado na bandeja (0% de CPU).
- **Notificações com a janela fechada:** respeitam as conversas silenciadas no celular.
- **Senha opcional:** bloqueia a janela e esconde o conteúdo das notificações.
- **Tema escuro ou claro.**
- **Links externos** abrem no seu navegador padrão. **Downloads** vão para `~/Downloads`.

## Requisitos

- Linux com bandeja do sistema (KDE, GNOME com extensão AppIndicator, XFCE, Cinnamon etc.)
- Python 3 com PyQt6 e QtWebEngine. O instalador cuida disso em:
  - Ubuntu / Debian / Mint
  - Arch / Manjaro
  - Fedora
  - openSUSE

## Instalação

```bash
git clone https://github.com/Penoi/zapp-linux.git
cd zapp-linux
./install.sh
```

Rode como usuário normal, **sem `sudo`**. O script só pede a senha para instalar as
dependências. Para o Zapp abrir junto com o computador, escondido na bandeja:

```bash
./install.sh --autostart
```

Depois é só abrir **Zapp** no menu de aplicativos (ou rodar `zapp` no terminal).

## Primeiro uso

1. Abra o Zapp e escaneie o QR code do WhatsApp Web com o celular.
2. **Notificações com a janela fechada (recomendado):** botão direito no ícone da bandeja
   → **Config** → **Conectar**. No celular, vá em *WhatsApp → Aparelhos conectados →
   Conectar um aparelho* e escaneie o código. Ele aparece como **"Zapp (Linux)"**.

Sem esse passo o Zapp funciona normalmente, mas o WhatsApp não congela na bandeja,
porque é ele quem gera as notificações.

## Configurações

Botão direito no ícone da bandeja → **Config**:

| Opção        | O que faz                                                        |
|--------------|------------------------------------------------------------------|
| Tema         | Escuro ou claro                                                  |
| Notificações | Conecta ou desconecta o aviso de mensagens com a janela fechada  |
| Senha        | Define, troca ou remove a senha de bloqueio                      |

Para fechar o Zapp de vez: botão direito na bandeja → **Close zapp**.

## Privacidade

- Tudo fica só no seu computador: `~/.config/zapp` (configuração) e
  `~/.local/share/zapp` (sessão do WhatsApp), com acesso só para o seu usuário.
- O notificador (`zapp-notify`) só **recebe** avisos de mensagem. Ele não envia mensagens,
  não marca como lida e não mostra você como "online".
- A senha é guardada como hash (scrypt), nunca em texto puro.

## Desinstalar

```bash
./uninstall.sh           # remove o app, mantém a sessão do WhatsApp
./uninstall.sh --purge   # remove também a sessão e a configuração
```

Se conectou as notificações, também dá para removê-las no celular em
*Aparelhos conectados*.

## Problemas comuns

- **O ícone não aparece na bandeja (GNOME):** instale a extensão
  *AppIndicator and KStatusNotifierItem Support*.
- **Notificações só chegam com a janela aberta:** conecte as notificações em
  **Config → Conectar**. O instalador compila o notificador se você tiver Go (1.21+);
  sem Go, em x86_64 ele baixa o binário da release do GitHub e confere o checksum.
  Em outras arquiteturas (ARM etc.) é preciso ter o Go instalado.
- **`zapp` não é encontrado no terminal:** adicione `~/.local/bin` ao seu `PATH`
  ou abra pelo menu de aplicativos.

## Arquivos

```
install.sh      instalador
uninstall.sh    desinstalador
zapp.py         aplicativo (bandeja + janela do WhatsApp)
zapp.svg        ícone
notify/         código do notificador em Go (whatsmeow)
```

## Licença

MIT. Projeto independente, sem relação com o WhatsApp ou a Meta.
