# 合成建档许可命令行入口

本入口属于02号议题的实现子任务，与[建档事务契约](onboarding.md)共用既有许可业务。它只为已有`local_research`监护测试账号和准确的虚构资料签发一次许可，不创建账号、儿童、监护关系或用途同意，也不签发真实监护批准。网页和HTTP接口不能调用本入口自行签发。

## 调用

先使用[身份入口](identity.md)建立受控本机监护测试账号，保留其账号标识。运行目录、数据库和服务必须对应同一项目；本入口不会启停服务。

在项目根目录准备虚构资料文件，例如`outputs/product/fictional-profile.json`：

```json
{"nickname":"合成小星","ageYears":6,"gender":"undisclosed"}
```

只填写虚构资料，不录入真实儿童信息。文件由`ChildProfile.model_validate_json`强类型解析：年龄必须是整数，拒绝字符串年龄、布尔值和未知字段。字段沿用`nickname`、`birthDate?`、`ageYears?`、`gender?`、`avatarAssetId?`；昵称按既有规则去除首尾空白并规范化，出生日期和年龄同时提供时须一致。具体规则继续由现有业务校验，不能借命令行绕过昵称、年龄或头像限制。

将下例账号标识替换为身份入口返回的已有账号UUID。输出目录须已存在，输出文件须尚不存在：

```sh
SHENBAN_ALLOW_SYNTHETIC_DATA=1 bash scripts/product/onboarding.sh \
  --user-id '替换为已有监护测试账号UUID' \
  --profile-json outputs/product/fictional-profile.json \
  --permission-output outputs/product/private-onboarding.txt
```

脚本通过`uv`在项目根目录执行，不自行打开合成模式。默认关闭；只有环境变量`SHENBAN_ALLOW_SYNTHETIC_DATA`精确为`1`才允许签发。`SHENBAN_PRODUCT_DATABASE`沿用项目设置，默认是`outputs/product/state.sqlite3`。从其他目录调用脚本时，使用脚本绝对路径；相对资料路径、输出路径和数据库路径均按项目根目录解释。

成功返回码为`0`。标准输出只显示账号、许可文件路径和到期时间，不显示资料内容或验证引用。私有文件仅含验证引用及换行，供同一账号的建档流程使用，不应写入日志、截图或Git。

## 文件及失败行为

许可文件使用`0600`权限及`O_EXCL`排他创建，既有普通文件和符号链接均不覆盖；拒绝跟随输出文件本身的符号链接。即使调用环境允许更宽权限，文件仍限制为当前用户读写。目录不存在时直接报错，不自动创建目录。

未启用合成模式、账号不存在或无监护测试资格、资料格式或业务校验失败，以及文件不可读写时返回`2`。格式错误不回显输入值。签发失败会清理本次新建的输出文件，既有文件及其权限不改变。

许可有效期沿用既有业务的30分钟，绑定账号、规范化资料摘要及测试协议版本，只能完成一个儿童档案。修改资料或换用其他账号会被拒绝；到期后重新签发到新文件，不延长旧许可。准备同意和最终建档仍必须分别调用实际业务接口，许可本身不代表必要服务已经同意。

数据库签发和私有文件写入不是同一个事务。若签发后磁盘写入失败，本入口不报告成功并删除本次输出文件；数据库中的未使用许可会按既有期限失效，不能将该失败当作建档完成。

## 定向验证

```sh
uv run --no-cache --offline --frozen --no-sync -m unittest tests.product.test_onboarding_cli -v
uv run --no-cache --offline --frozen --no-sync mypy src/shenban/product/onboarding_cli.py tests/product/test_onboarding_cli.py
uv run --no-cache --offline --frozen --no-sync ruff check src/shenban/product/onboarding_cli.py tests/product/test_onboarding_cli.py
bash -n scripts/product/onboarding.sh
```

测试使用临时目录和实际数据库，执行公开命令行及脚本；过期、账号和资料绑定通过真实建档接口检查。测试不替换内部签发业务，不调用真实监护服务，也不作为65、66号正式身份及隐私条件的通过证据。
