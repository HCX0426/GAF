# certs

本地 TLS 证书目录。仓库只提交 `generate_dev_cert.ps1` 与 `.gitignore`，证书文件本身不入库
（`*.pem`、`*.csr`、`*.srl` 被忽略）。

## 入口

`generate_dev_cert.ps1`：用 OpenSSL 生成 `ca.pem`（CA 根证书）、`server-cert.pem`、
`server-key.pem`。

## 职责

- 为 Daphne 的 HTTPS 与 Agent 的 `wss://` 连接提供自签证书。
- Agent 端通过 `GAF_SSL_CA_FILE=certs/ca.pem` 信任这张自签 CA。

## 依赖

外部依赖 OpenSSL（`openssl` 需在 `PATH` 上）。不 import 任何 Python 代码，也不被 Python 代码
直接 import——settings 只按路径读取。

## 接口

无代码接口。唯一契约是三个固定文件名：`ca.pem`、`server-cert.pem`、`server-key.pem`。

## 不管什么

- 正式证书签发与轮换（单机自用、只绑 `127.0.0.1`，默认直接走 HTTP，不需要证书）。
- TLS 终止与反向代理（无服务器形态，不做）。
- 证书内容的校验逻辑（在 `workers` 与启动脚本里读，不在这里实现）。

## 测试

无自动化测试。手工验证：生成后 `openssl x509 -in certs/server-cert.pem -noout -subject` 能读到主题。
