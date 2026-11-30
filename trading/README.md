# LaunchGuard — نظام رصد وتقييم إصدارات عملات Solana + شبكة معرفة الكتب

نظام مستقل داخل مجلد `trading/` (لا علاقة له بكود OpenCut). بايثون فقط، بلا أي مكتبات خارجية.

> **تداول ورقي فقط.** النظام لا يوقّع ولا يرسل أي معاملة ولا يتعامل مع مفاتيح خاصة.
> الدرجة تصف بنية الحائزين ومخاطر البيع المركّز؛ ليست توقعاً لارتفاع السعر وليست نصيحة مالية.

## المكوّنات

| الوحدة | الملف | الوظيفة |
|---|---|---|
| RADAR | `connectors/dexscreener.py`, `connectors/pumpportal.py`, `pipeline.cycle` | اكتشاف العملات الجديدة (قائمة DexScreener + بث PumpPortal اللحظي عبر WebSocket) وتحديث السعر والقيمة السوقية والحجم |
| SHIELD | `shield.py` | بوابات التأهيل: العمر، القيمة السوقية، الحجم، ضغط البيع، شراء المطوّر عند الإطلاق، المطوّر المتسلسل، التجميع المفرط في خانة الإطلاق |
| SCANNER | `scanner.py`, `mathx.reconstruct_movements` | إعادة بناء أرصدة كل محفظة من المعاملات: سعر الدخول، ما بيع، ما بقي، أول 20 مشترٍ |
| CARTOGRAPHER | `cartographer.py` | ربط المحافظ التابعة لمشغّل واحد: مموّل مشترك، تحويلات مباشرة، شراء مجمّع في نفس المعاملة، شراء مشترك في خانة الإطلاق |
| GUARD | `scanner.py` (DevProfile) | توزيع المعروض في خانة الإطلاق وحيازة المطوّر الحالية |
| ORB | `orb.py` | خمسة أبعاد لمخاطر الحائزين ← درجة 0–100 (النجاح ≥ 85 وكل بُعد ≥ 60 وتغطية ≥ 60% وبلا أعلام حرجة) |
| الحساب الورقي | `paper.py` | حساب تجريبي (10,000$) يتزامن مع الأسعار الحية: مخاطرة 1% للصفقة محسوبة مع الرسوم والانزلاق، سقف 5% للمركز و2% من المجمّع، ثلاثة مراكز كحد أقصى، وقف 30%، جني جزئي عند ‎+2R، وقف متحرك، وقف زمني 90 دقيقة، حد خسارة يومي 3% |
| شبكة المعرفة | `kb/index.py`, `knowledge/cards/` | 477 بطاقة مفاهيم من الكتب الخمسة، بحث نصي + رسم بياني للعلاقات |
| الموصلات | `connectors/`, `mcp_server.py` | DexScreener، Solana RPC، Telegram، وخادم MCP لـ Claude |

## الرياضيات

إعادة بناء الرصيد لكل محفظة *i* في كل معاملة:

    ΔT_i   = Σ_j (T_post_ij − T_pre_ij) / 10^d
    ΔSOL_i = (ΔLamports_i + ΔWSOL_i) / 10^9

تغيّر توكن بلا مقابل SOL = تحويل مباشر لا شراء من السوق. المحفظة التي تظهر طرفاً مقابلاً في أغلب الصفقات هي المجمّع (pool).

عتبة السيولة الحرجة (نموذج x·y=k):

    R_est = L_usd / (2 × P_usd)
    Q_critical(D) = R_est × [(1 − D)^(−1/2) − 1]

بيع 41.4% من احتياطي التوكن في المجمّع يهبط بالسعر 50%. لذلك يُقاس حجم أي تكتّل محافظ نسبةً إلى السيولة لا إلى المعروض الكلي. عندما لا تُعلن المنصة رقم سيولة (منحنى pump.fun) يُقدَّر الاحتياطي من نموذج المنحنى الافتراضي، ويُذكر ذلك في `reserves_source`.

## التشغيل

```bash
cd trading
python3 -m unittest tests.test_launchguard        # الاختبارات
python3 -m launchguard demo                        # تجربة كاملة بلا إنترنت (إطلاق سليم مقابل إطلاق مجمّع)
python3 -m launchguard radar                       # عملات جديدة حية مع نتيجة البوابة
python3 -m launchguard scan <MINT>                 # تحليل كامل لعملة
python3 -m launchguard paper-run --minutes 30      # الحلقة الحية على الحساب الورقي
python3 -m launchguard paper-status
python3 -m launchguard kb-search "وقف الخسارة عند الاختراق"
```

متغيرات البيئة: `SOLANA_RPC_URL` (نقطة RPC خاصة)، `TELEGRAM_BOT_TOKEN` و`TELEGRAM_CHAT_ID` (تنبيهات)، `LAUNCHGUARD_DB`.

## قيد مهم: RPC العام

نقطة Solana العامة ترفض `getTokenLargestAccounts` وتحدّ المعدّل بشدة، فلا يمكن معرفة أرصدة الحائزين الحالية بدقة لعملة فيها آلاف المعاملات. لذلك تتخطى الحلقة الحية أي عملة يتجاوز عدد معاملاتها `--tx-budget` (تظهر `skipped`) ولا تُصدر لها درجة؛ عملياً هذا يستبعد معظم العملات النشطة. مع نقطة RPC خاصة (ضعها في `SOLANA_RPC_URL`) يجلب النظام أرصدة أكبر 20 حائزاً مباشرة وتكتمل التغطية.

غير منفَّذ بعد: سجل إطلاقات المطوّر السابقة ونسبة تخرّجها (يحتاج مفهرساً؛ الحقلان `dev_prior_launches` و`dev_prior_graduated` جاهزان للتغذية).

## الدخول في الحلقة الحية

العملة التي تنجح في ORB لا تُشترى فوراً: تدخل قائمة مراقبة لمدة 10 دقائق ويُفتح المركز فقط إذا اجتازت `pipeline.entry_ok` (تغيّر 5 دقائق بين ‎−12% و‎+20%، خمس عمليات شراء على الأقل في 5 دقائق، الشراء أكثر من البيع، وتغيّر الساعة موجب) وبوابة السوق معاً. هذه العتبات اختيارات أولية غير مُختبرة إحصائياً. البث اللحظي يحتاج `pip install websockets`؛ بدونه أو مع `--no-stream` يُكتفى بقائمة DexScreener.

## شبكة المعرفة

`knowledge/cards/*.json` بطاقات مُعاد صياغتها (لا نصوص منقولة) من: Brooks «Trading Price Action: Trading Ranges»، Aziz «How to Day Trade for a Living»، Fabozzi «Short Selling»، Pryor «7 Charting Tools for Spread Betting»، Dunford & Blackmore «Price Action Trading Course». كل بطاقة: ملخص، قواعد قابلة للاختبار، وسوم، بطاقات مرتبطة، الفصل والصفحات، وصلتها بإصدارات العملات.

الفهرس (`data/kb.db`، يُبنى تلقائياً) = بحث BM25 + حواف: إحالات صريحة، وسوم مشتركة موزونة، وتسلسل الفصل. البحث يوسّع النتائج قفزة واحدة في الرسم البياني، ويقبل العربية. كل تقرير ORB يُرفق به «playbook» من البطاقات المناسبة لحالة العملة.

النص الكامل للكتب لا يُرفع إلى المستودع. لإضافته محلياً من نسختك:
`pdftotext -layout book.pdf book.txt && python3 -m launchguard kb-ingest <book_id> book.txt`

## Claude: وكلاء وسير عمل وموصل

- `.mcp.json` ← خادم `launchguard` (أدوات: `kb_search`, `kb_card`, `kb_topics`, `kb_path`, `kb_pages`, `scan_token`, `radar_latest`, `paper_status`, `recent_reports`)
- `.claude/agents/trading-launch-analyst.md`, `trading-librarian.md`, `trading-risk-officer.md`
- `.claude/workflows/trading-launch-review.js` ← رادار ← فحص ← قواعد الكتب ← مراجعة متشككة لكل حكم
