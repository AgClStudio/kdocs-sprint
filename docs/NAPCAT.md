# NapCat 安装与配置（新人完整版）

> 照这个走，20 分钟内能从零跑到「群里一发链接就自动填表」。
> 本工具**不自带** NapCat（原因见文末）。

---

## ⚠️ 先看这两条

1. **一定用小号**。NapCat 是非官方客户端，腾讯会打击，主号有封号风险。
2. **NapCat 要往 QQ 里注入 DLL，所以每次都要管理员权限**（会弹 UAC，点"是"）。

---

## 前提条件

| 需要 | 说明 |
| --- | --- |
| Windows 10 / 11 | 只支持 Windows |
| 已装 QQ（NT 版） | NapCat 是"启动你装的 QQ 并注入"，所以 QQ 必须先装着 |
| Python 3.10+ | 本项目要 |
| 一个 QQ 小号 | 已经在你要盯的那个群里 |

---

## 5 步跑通

```
1. 下载 NapCat 的 zip，解压到 D:\NapCat（路径不能有中文和空格）
2. 完全退出 QQ（托盘右键 → 退出，不是关窗口）
3. 双击 D:\NapCat\napcat\launcher-user.bat  → UAC 点"是" → QQ 弹出 → 小号登录
4. 打开本项目的 watch-groups.bat → 填小号 QQ 号 → 点「绑定并写入配置」
5. 完全退出 QQ → 双击 launch-all.bat → 再打开 watch-groups.bat 点「开始盯群」
```

看到 `✓ 已连上，正在拉取群列表…` 就成功了。

以后日常只双击 **`launch-all.bat`** 一个文件就够了。

---

## 一、下载

官方渠道：

- 文档站：<https://napneko.pages.dev/>
- GitHub Releases：<https://github.com/NapNeko/NapCatQQ/releases>

Windows 上常见两个包，任选一个：

| 包名 | 特点 |
| --- | --- |
| `NapCat.Shell.Windows.Node.zip` | 启动器是 `napcat\launcher-user.bat` |
| `NapCat.Shell.Windows.Framework.zip` | 启动器是 `napiLoader.bat` |

**解压注意**：路径不能有中文、不能有空格。

```
✅ D:\NapCat
❌ D:\我的软件\NapCat
❌ C:\Program Files\NapCat       ← 有空格
```

---

## 二、启动（关键：QQ 必须由 NapCat 启动）

```text
1. 托盘右键退出 QQ  ← 必须是"退出登录/退出"，关窗口只是收进托盘
2. 右键 NapCat 的启动器 → 以管理员身份运行
3. 弹出 QQ 登录界面 → 用【小号】登录
```

启动器路径：

| 包 | 启动器 |
| --- | --- |
| Node 版 | `D:\NapCat\napcat\launcher-user.bat` |
| Framework 版 | `D:\NapCat\napiLoader.bat` |

> 本项目根目录的 **`launch-all.bat`** 已经把这些包好了：它会自动关掉 QQ、
> 用 `napimain.exe` 带 NapCat 启动 QQ、等你登录、然后自动开始盯群。
> 所以**日常直接用 `launch-all.bat` 就行**，不用手动点 NapCat 的启动器。

### 怎么确认 NapCat 真的活着

NapCat 启动成功后，会有一个黑窗口在打印日志。找这三样：

```text
[NapCat] [WebUi] WebUi User Panel Url: http://127.0.0.1:6099/webui?token=xxxxxxxx
[Framework] 登录服务已连接
```

再验证端口（浏览器访问或 PowerShell）：

```powershell
# 6099 = NapCat 面板（活着就有）
Test-NetConnection 127.0.0.1 -Port 6099
# 3001 = 消息通道（配好 WebSocket 才有）
Test-NetConnection 127.0.0.1 -Port 3001
```

**6099 不通 = NapCat 没启动**（你打开的是普通 QQ），这时候配什么都没用。

---

## 三、配置 WebSocket（让本工具能收到消息）

### 方式 A：让工具自动写（推荐）

1. 小号已经在 NapCat 里登录成功
2. 打开 `watch-groups.bat`
3. 填「机器人 QQ 号」→ 点「**绑定并写入配置**」
4. **完全退出 QQ，重新用 `launch-all.bat` 启动一次**（配置只在启动时读）

它写进 `D:\NapCat\config\onebot11_<QQ号>.json` 的内容：

```json
{
  "network": {
    "websocketServers": [
      { "name": "my-bot", "enable": true, "host": "127.0.0.1",
        "port": 3001, "messagePostFormat": "array", "token": "" }
    ]
  }
}
```

> `token` 留空，因为只监听本机 `127.0.0.1`。如果你填了 token，
> `watch-groups.bat` 里的 Token 也要填一样的值。

### 方式 B：手动在 WebUI 里点

1. 打开控制台打印的那个地址：`http://127.0.0.1:6099/webui?token=xxxx`
   （`token` 后面那串就是登录口令，直接从控制台复制）
2. 左侧「**网络配置**」→「**添加**」
3. 类型选 **WebSocket 服务器**
4. 端口填 `3001`，主机 `127.0.0.1`，Token 留空
5. **保存** → 确认那一行是"启用"状态
6. 重启 QQ（用 `launch-all.bat`）

---

## 四、验证连通

1. 双击 `watch-groups.bat`
2. 点「开始盯群」

成功的样子：

```text
连接 ws://127.0.0.1:3001 …
✓ 已连上，正在拉取群列表…
实际登录：你的小号（10000001）
取到 45 个群
开始盯群（没勾群 = 所有群都收）
```

群列表会自动拉出来。**搜群名或群号，勾上你要听的群**，勾选会记住。

---

## 五、常见报错对照表

| 你看到的 | 真正原因 | 怎么办 |
| --- | --- | --- |
| `文件已损坏，请重新安装QQ` | NapCat 这个版本不支持你装的 QQ 版本，注入被 QQ 的完整性检查拦了。**QQ 本身没坏** | 换一个 NapCat 包（换个版本/换 Framework 版）。确认 QQ 还能正常打开 |
| 双击启动器，黑窗口一闪就没了 | 正常 —— 启动器把 QQ 拉起来后自己就退了 | 看 QQ 有没有弹出来 |
| 启动器秒退且 QQ 没弹出来 | 少了管理员权限 | 右键 → 以管理员身份运行 |
| `连不上 3001`，6099 也不通 | QQ 是**普通启动**的，没注入 NapCat | 用 `launch-all.bat`，别手动开 QQ |
| `连不上 3001`，但 6099 通 | 配置没写或没生效 | 点「绑定并写入配置」，然后**重启 QQ** |
| 连上了但群列表是空的 | 小号没加任何群，或刚登录还没同步 | 把小号拉进群，或在 QQ 里看一眼群列表 |
| 群里发链接但没反应 | 没勾那个群 | 在群列表里勾上它（勾选空 = 收所有群） |
| QQ 一启动就登了上次的号 | QQ 的"快速登录" | 在 QQ 里**退出登录**再登，或在 QQ 设置里关掉「自动登录/记住密码」 |
| 登进去后提示扫码/验证 | 新设备登录风控 | 按提示扫码或用手机确认一次 |

---

## 六、换小号

- NapCat 只读**当前登录那个 QQ 号**的配置文件
- 我们的「绑定」会**给所有登录过的号都写一遍**，所以登哪个都能连
- 换号后工具会用 `get_login_info` 自动跟上，并更新界面显示的号

换号步骤：QQ 里**退出登录** → 登另一个小号 → `watch-groups.bat` 点「停止」再「开始盯群」。

---

## 七、不想要了怎么彻底清掉

```text
1. QQ 里退出登录 → 用正常方式打开 QQ，确认没有 NapCat 的黑窗口
2. 删除 D:\NapCat 整个目录
3. 取消开机自启：
   a. 打开 watch-groups.bat，把「开机自动启动并开始盯群」的勾去掉
   b. 右键 setup-autostart.bat → 以管理员身份运行，选删除（或运行 setup-autostart.bat --remove）
```

**你的 QQ 不会被改坏**——NapCat 是运行时注入，不改 QQ 的安装文件。

---

## 为什么不打包在仓库里

1. **它是第三方程序**，作者是 NapNeko，不是本项目。打包分发等于替别人发布二进制
2. 它的 **GitHub Releases 目前是空的**（仓库也几乎清空），从非官方镜像转发来源不可核验的二进制，风险太高
3. 包有 **100MB+**，塞进 git 仓库会让所有人 clone 都变慢
4. 它需要**跟着 QQ 版本更新**，打包的那份很快失效

所以只提供安装说明。你自己下一次就行，只需要一次。
