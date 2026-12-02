# Hands-on: «Капсула времени» на AWS Step Functions

## Цель

Собрать рабочий процесс (workflow) из трёх сервисов и увидеть главную возможность AWS Step Functions: сервис сам ведёт процесс по шагам, ждёт нужное время, повторяет сбойные шаги и перехватывает ошибки. Писать для этого код-«дирижёр» не нужно.

Сценарий: пользователь отправляет «капсулу» — название, сообщение и через сколько секунд её открыть.

1. Lambda-функция `ind-validate-capsule` проверяет данные.
2. Step Functions сам, без Lambda, записывает капсулу в DynamoDB со статусом `SEALED`.
3. Состояние `Wait` ждёт указанное время. За ожидание не платят и сервер при этом не работает.
4. Step Functions меняет статус на `OPENED`.

```
StartExecution ─► ValidateCapsule (Lambda) ─► SaveCapsule (DynamoDB PutItem)
                     │ ValidationError            │ любая ошибка
                     ▼                            ▼
               CapsuleRejected (Fail)      TechnicalFailure (Fail)
                                                  ▲
SaveCapsule ─► WaitUntilOpen (Wait N сек) ─► OpenCapsule (DynamoDB UpdateItem) ─► CapsuleOpened (Succeed)
```

Сценарий свой. За основу взяты руководства AWS [1] и [2]: интеграция с Lambda и прямые вызовы DynamoDB из Step Functions.

## Что нужно перед началом

- Свой аккаунт AWS. Бюджет ZeroSpend из ЛР2 включён.
- Регион **eu-north-1 (Stockholm)**.
- Права на IAM, Lambda, DynamoDB и Step Functions.
- **AWS CloudShell** (значок `>_` в верхней панели консоли). CloudShell работает с правами пользователя консоли, поэтому ключи доступа не нужны и нигде не хранятся.
- Файлы практики из этого репозитория:

```
src/lambda_function.py          # код проверки капсулы
src/state_machine.asl.json      # определение машины состояний (Amazon States Language)
src/sfn-trust-policy.json       # кто может принять роль Step Functions
src/sfn-permissions.json        # права машины состояний (минимальные)
src/sfn-permissions-broken.json # те же права без dynamodb:PutItem (для проверки)
src/lambda-trust-policy.json    # доверие для роли Lambda
inputs/ok.json, inputs/bad.json # входные данные
```

Все ресурсы называются с префиксом `ind-` и получают тег `Lab=individual`.

**Стоимость.** Одна успешная капсула — около 6 переходов состояний. Бесплатный уровень Step Functions — 4 000 переходов в месяц [3]. Lambda и DynamoDB в режиме On-Demand при десятке запусков укладываются в бесплатный уровень. Ожидаемая стоимость практики — $0.

## Шаги

### Шаг 0. Подготовить CloudShell

Загрузите папку с практикой в CloudShell. Можно выполнить `git clone <ссылка на репозиторий>` или загрузить zip через *Actions → Upload file* и распаковать его. Затем:

```bash
cd ind-step-functions
export AWS_REGION=eu-north-1
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)

# подставляем номер аккаунта в шаблоны (в репозитории номера нет)
mkdir -p build
for f in src/*.json; do sed "s/ACCOUNT_ID/$ACCOUNT_ID/g" "$f" > "build/$(basename "$f")"; done
ls build
```

### Шаг 1. Таблица DynamoDB

```bash
aws dynamodb create-table \
  --table-name ind-capsules \
  --attribute-definitions AttributeName=capsuleId,AttributeType=S \
  --key-schema AttributeName=capsuleId,KeyType=HASH \
  --billing-mode PAY_PER_REQUEST \
  --tags Key=Lab,Value=individual
aws dynamodb wait table-exists --table-name ind-capsules
```

### Шаг 2. Lambda-функция проверки

```bash
aws iam create-role --role-name ind-lambda-role \
  --assume-role-policy-document file://build/lambda-trust-policy.json \
  --tags Key=Lab,Value=individual
aws iam attach-role-policy --role-name ind-lambda-role \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
sleep 10   # роль IAM становится доступной не сразу

(cd src && zip -q ../build/function.zip lambda_function.py)
aws lambda create-function \
  --function-name ind-validate-capsule \
  --runtime python3.12 \
  --handler lambda_function.lambda_handler \
  --role arn:aws:iam::$ACCOUNT_ID:role/ind-lambda-role \
  --zip-file fileb://build/function.zip \
  --timeout 10 \
  --tags Lab=individual
```

Функция выбрасывает исключение `ValidationError`. Имя класса становится именем ошибки в Step Functions, и по этому имени машина состояний её перехватывает.

### Шаг 3. Роль для Step Functions

Права выдаются ролью. Машина состояний может только вызвать одну функцию и записать в одну таблицу.

```bash
aws iam create-role --role-name ind-sfn-role \
  --assume-role-policy-document file://build/sfn-trust-policy.json \
  --tags Key=Lab,Value=individual
aws iam put-role-policy --role-name ind-sfn-role \
  --policy-name ind-sfn-permissions \
  --policy-document file://build/sfn-permissions.json
sleep 10
```

### Шаг 4. Машина состояний

```bash
SM_ARN=$(aws stepfunctions create-state-machine \
  --name ind-capsule-workflow \
  --type STANDARD \
  --definition file://build/state_machine.asl.json \
  --role-arn arn:aws:iam::$ACCOUNT_ID:role/ind-sfn-role \
  --tags key=Lab,value=individual \
  --query stateMachineArn --output text)
echo $SM_ARN
```

Ошибка `Neither the global service principal states.amazonaws.com ... is authorized to assume the provided role` означает, что роль ещё не распространилась. Подождите 10–20 секунд и повторите команду.

Откройте **Step Functions → State machines → ind-capsule-workflow → Edit**. Workflow Studio покажет граф из определения. 📸 *Скриншот 1: граф машины состояний.*

### Шаг 5. Главная возможность: запуск с ожиданием

```bash
EXEC_OK=$(aws stepfunctions start-execution --state-machine-arn $SM_ARN \
  --name ok-$(date +%s) --input file://inputs/ok.json \
  --query executionArn --output text)

# во время ожидания капсула уже сохранена, но ещё «запечатана»
sleep 10
aws dynamodb scan --table-name ind-capsules \
  --query 'Items[].{id:capsuleId.S,status:status.S}' --output table
```

Откройте запуск в консоли (**Executions → ok-…**). Шаг `WaitUntilOpen` подсвечен синим (In progress). 📸 *Скриншот 2: граф во время ожидания и строка `SEALED` в таблице.*

Через минуту:

```bash
aws stepfunctions describe-execution --execution-arn $EXEC_OK --query status
aws dynamodb scan --table-name ind-capsules \
  --query 'Items[].{id:capsuleId.S,status:status.S,opened:openedAt.S}' --output table
```

📸 *Скриншот 3: статус `SUCCEEDED`, зелёный граф, в таблице `OPENED` и время `openedAt`.*

Минуту ожидания процесс провёл без работающего сервера и без Lambda, которая бы «спала» и тратила деньги. Это и есть главная возможность сервиса. Standard-процесс может ждать так до одного года [4].

## Проверка «что будет, если»

### Проверка 1. Неверные входные данные

```bash
EXEC_BAD=$(aws stepfunctions start-execution --state-machine-arn $SM_ARN \
  --name bad-$(date +%s) --input file://inputs/bad.json \
  --query executionArn --output text)
sleep 5
aws stepfunctions describe-execution --execution-arn $EXEC_BAD \
  --query '{status:status,error:error,cause:cause}'
```

Ожидаемый результат: `FAILED` с ошибкой `CapsuleRejected`. В `cause` будет текст Lambda: `title пустой; openInSeconds должен быть от 10 до 300`. Блок `Catch` поймал `ValidationError` по имени и сразу перевёл процесс в состояние `CapsuleRejected`. `Retry` не сработал, потому что повторять запрос с неверными данными бессмысленно. В DynamoDB ничего не записалось. 📸 *Скриншот 4.*

### Проверка 2. Нехватка прав

Уберём из политики роли `dynamodb:PutItem`:

```bash
aws iam put-role-policy --role-name ind-sfn-role \
  --policy-name ind-sfn-permissions \
  --policy-document file://build/sfn-permissions-broken.json
sleep 15
EXEC_DENIED=$(aws stepfunctions start-execution --state-machine-arn $SM_ARN \
  --name denied-$(date +%s) --input file://inputs/ok.json \
  --query executionArn --output text)
sleep 5
aws stepfunctions describe-execution --execution-arn $EXEC_DENIED \
  --query '{status:status,error:error,cause:cause}'
```

Ожидаемый результат: проверка в Lambda проходит (шаг зелёный), а `SaveCapsule` падает. В `cause` будет сообщение DynamoDB: `... is not authorized to perform: dynamodb:PutItem on resource ...table/ind-capsules`. Блок `Catch` с `States.ALL` переводит процесс в `TechnicalFailure`. Машина состояний вызывает DynamoDB от имени своей роли, поэтому права браузера или CloudShell здесь роли не играют. 📸 *Скриншот 5: красный шаг SaveCapsule и текст ошибки.*

Верните права:

```bash
aws iam put-role-policy --role-name ind-sfn-role \
  --policy-name ind-sfn-permissions \
  --policy-document file://build/sfn-permissions.json
```

### Проверка 3. Превышение ограничения (по желанию)

Размер входных данных запуска ограничен 256 KiB [4]:

```bash
python3 -c "import json; json.dump({'title':'big','message':'x'*300000,'openInSeconds':30}, open('build/too-big.json','w'))"
aws stepfunctions start-execution --state-machine-arn $SM_ARN \
  --name big-$(date +%s) --input file://build/too-big.json
```

Ожидаемый результат: API отклоняет запрос ещё до создания запуска, и запуск не появляется в списке Executions. Ошибка проверки параметра `input` сообщает, что длина должна быть не больше 262144. Запишите точный текст в отчёт. Большие данные кладут в S3 или DynamoDB, а между шагами передают только ссылку.

## Проверка результата

- [ ] Запуск `ok-…` в статусе `SUCCEEDED`, в таблице есть капсула со статусом `OPENED` и временем `openedAt`.
- [ ] Запуск `bad-…` в статусе `FAILED`, ошибка `CapsuleRejected`, новой записи в таблице нет.
- [ ] Запуск `denied-…` в статусе `FAILED` на шаге `SaveCapsule` с текстом `not authorized to perform: dynamodb:PutItem`.
- [ ] В коде и репозитории нет ключей доступа и номера аккаунта: номер подставляется в `build/` только внутри CloudShell.

## Удаление ресурсов

```bash
aws stepfunctions delete-state-machine --state-machine-arn $SM_ARN
aws lambda delete-function --function-name ind-validate-capsule
aws logs delete-log-group --log-group-name /aws/lambda/ind-validate-capsule
aws dynamodb delete-table --table-name ind-capsules

aws iam delete-role-policy --role-name ind-sfn-role --policy-name ind-sfn-permissions
aws iam delete-role --role-name ind-sfn-role
aws iam detach-role-policy --role-name ind-lambda-role \
  --policy-arn arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole
aws iam delete-role --role-name ind-lambda-role
```

Затем откройте **Resource Groups → Tag Editor**, выберите регион eu-north-1 и тип *All supported resource types*, найдите тег `Lab = individual`. Список должен быть пустым. Через день проверьте **Billing and Cost Management → Bills**.

## Вариант без CloudShell: через консоль AWS

Я выполнял практику этим способом: в новом аккаунте CloudShell не запускался, пока AWS проверял аккаунт. Новый аккаунт на бесплатном плане работает только в одном регионе, у меня это eu-north-1. Порядок тот же, все ресурсы получают тег `Lab=individual`.

1. **DynamoDB → Create table.** Имя `ind-capsules`, ключ раздела `capsuleId` (String), настройки по умолчанию (On-demand).
2. **Lambda → Create function.** Имя `ind-validate-capsule`, Python 3.12. Роль создаётся автоматически с базовыми правами на CloudWatch Logs. Затем *Code → Update → Update from a .zip file*: zip-архив с `src/lambda_function.py`.
3. **Step Functions → Create state machine.** Имя `ind-capsule-workflow`, тип Standard. *Actions → Import definition* → `src/state_machine.asl.json`.
4. **Config → Permissions → Customize → Create new role.** Имя `ind-sfn-role`. Консоль сама составляет политику по определению машины. В *Define parameters* укажите `ind-validate-capsule` и `ind-capsules`. Из списка действий DynamoDB уберите лишние `GetItem` и `DeleteItem`. Политика сохранится как `ind-sfn-rolePolicy`.
5. **Create**, затем **Execute.** Имя запуска `ok-1`, вход — содержимое `inputs/ok.json`. Таблицу смотрите в *DynamoDB → Explore items*.
6. **Проверка прав.** *IAM → Policies → ind-sfn-rolePolicy → Edit*: удалите строку `"dynamodb:PutItem"` и сохраните. Запустите `denied-1`. Чтобы вернуть права, откройте *Policy versions*, выберите Version 1 и нажмите *Set as default*.
7. **Удаление.** Удалите машину состояний, функцию, таблицу, роли `ind-sfn-role` и `ind-validate-capsule-role-…`, политику `ind-sfn-rolePolicy` и лог-группу `/aws/lambda/ind-validate-capsule`.

## Источники

1. AWS. *Invoke an AWS Lambda function with Step Functions.* https://docs.aws.amazon.com/step-functions/latest/dg/connect-lambda.html
2. AWS. *Perform DynamoDB CRUD operations with Step Functions.* https://docs.aws.amazon.com/step-functions/latest/dg/connect-ddb.html
3. AWS. *AWS Step Functions Pricing.* https://aws.amazon.com/step-functions/pricing/
4. AWS. *Step Functions service quotas.* https://docs.aws.amazon.com/step-functions/latest/dg/service-quotas.html
