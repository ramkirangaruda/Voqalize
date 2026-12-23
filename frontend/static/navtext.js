// Words on the driver screen and spoken turn prompts, in Hindi, English, Tamil and Kannada.
// Turn instructions are built from the server's steps (type + direction + road name).
// The Hindi, Tamil and Kannada wording should be checked by native speakers along with the
// rest of docs/wording-review.

export const UI = {
  en: {
    search: "Search here",
    whereTo: "Where to?",
    searchPlace: "Search a town, area or place",
    noPlace: "No place found. Try another spelling.",
    yourLocation: "Your location",
    start: "Start",
    resume: "Resume",
    pause: "Pause",
    paused: "Paused",
    steps: "Steps",
    fastest: "Fastest route for your truck",
    avoids: (r) => `Avoids ${r}`,
    via: (r) => `via ${r}`,
    same: "Same time",
    slower: (m) => `${m} min slower`,
    toll: (km) => `Tolls · ${km} km`,
    fits: "Fits your truck",
    reportsOn: (n) => (n === 1 ? "1 report on this route" : `${n} reports on this route`),
    then: "Then",
    recentre: "Re-centre",
    arrive: "arrival",
    arrived: "You have arrived",
    done: "Done",
    end: "End",
    endTrip: "End navigation?",
    endYes: "End",
    endNo: "Keep driving",
    report: "Report",
    reportTitle: "Report what you see",
    reportHint: "Or just say it: “low bridge here”.",
    held: "Stopped before a restriction",
    heldSub: "Saathi is finding another way",
    cantPass: "Your truck can't pass",
    truckFits: "Your truck fits",
    ahead: "Ahead on your route",
    nothingAhead: "Nothing reported ahead",
    offline: "No internet. Map and route kept on the phone.",
    mapSaved: (d, t) => `Map for this route saved offline (${d}/${t})`,
    noRoute: "No legal route for this truck.",
    offNetwork: (p) => `No roads for ${p} in the loaded map yet. Saathi knows Delhi NCR and Bengaluru and the highways around them.`,
    going: (p) => `Going to ${p}`,
    minutes: "min",
    hr: "hr",
    km: "km",
    m: "m",
    kmh: "km/h",
    sound: "Voice guidance",
    muted: "Voice guidance off",
    north: "North up",
    heading: "Heading up",
    theme: "Map theme",
    themes: { auto: "Auto", day: "Day", night: "Night" },
    gpsAsk: "Allow location for Highway Saathi so it can guide your truck.", gpsFailed: "The phone could not start GPS.", allow: "Allow", retry: "Retry",
    gps: { waiting: "Waiting for GPS", stale: "No GPS signal", off_route: "Off route", off_network: "Off mapped roads", off: "GPS off" },
    resumeTrip: "Navigation resumed",
    newRoute: "New route",
    nowVia: (r, km) => `Now via ${r} · ${km} km`,
    saved: "Saved for all drivers",
    confirmSave: "Saved at your location for every driver.",
    askYes: "Yes",
    askNo: "No",
    yes: "Save",
    no: "Cancel",
    stillThere: "Still there",
    gone: "Gone",
    thanks: "Thanks",
    hzBy: { driver: "Reported by a driver", confirmed: (n) => `Confirmed by ${n} drivers`, osm: "OpenStreetMap", sample: "Sample data" },
    zone: (km, name, win) => `${km} km inside ${name} (${win})`,
    sample: "sample rule, not official",
    sign: {
      tag: "Unverified",
      confirmed: "Street-photo sign, confirmed",
      title: (k) => `${k} sign`,
      kinds: { low_clearance: "Height limit", weight_limit: "Weight limit", axle_limit: "Axle limit", no_entry: "No trucks" },
      from: "Seen in a street photo · not on our map",
      there: "Sign is there",
      none: "No sign",
      photo: "Photo",
      checking: "Checking street photos for signs…",
      paused: "Street-photo sign check paused",
      count: (n) => (n === 1 ? "1 unverified sign" : `${n} unverified signs`),
    },
    mic: { ready: "Tap the mic and talk", off: "Voice is off on this server. Tap the mic to hear replies read aloud.", live: "Listening… tap to end", loud: "Reading replies aloud", quiet: "Tap the mic to hear replies" },
  },
  hi: {
    search: "यहाँ खोजें",
    whereTo: "कहाँ जाना है?",
    searchPlace: "शहर, इलाका या जगह खोजिए",
    noPlace: "कोई जगह नहीं मिली। दूसरी वर्तनी आज़माइए।",
    yourLocation: "आपकी जगह",
    start: "शुरू करें",
    resume: "फिर चलें",
    pause: "रोकें",
    paused: "रुका हुआ",
    steps: "मोड़",
    fastest: "आपके ट्रक के लिए सबसे तेज़ रास्ता",
    avoids: (r) => `${r} से बचकर`,
    via: (r) => `${r} से होकर`,
    same: "उतना ही समय",
    slower: (m) => `${m} मिनट ज़्यादा`,
    toll: (km) => `टोल · ${km} किमी`,
    fits: "आपका ट्रक निकल सकता है",
    reportsOn: (n) => `इस रास्ते पर ${n} रिपोर्ट`,
    then: "फिर",
    recentre: "वापस बीच में",
    arrive: "पहुँचेंगे",
    arrived: "आप पहुँच गए",
    done: "ठीक है",
    end: "बंद",
    endTrip: "नेविगेशन बंद करें?",
    endYes: "बंद करें",
    endNo: "चलते रहें",
    report: "रिपोर्ट",
    reportTitle: "जो दिख रहा है, बताइए",
    reportHint: "या बस बोलिए: “यहाँ नीचा पुल है”।",
    held: "पाबंदी से पहले रुके",
    heldSub: "साथी दूसरा रास्ता ढूँढ रहा है",
    cantPass: "आपका ट्रक नहीं निकल सकता",
    truckFits: "आपका ट्रक निकल सकता है",
    ahead: "आपके रास्ते पर आगे",
    nothingAhead: "आगे कोई रिपोर्ट नहीं",
    offline: "इंटरनेट नहीं है। नक्शा और रास्ता फ़ोन में रखा है।",
    mapSaved: (d, t) => `इस रास्ते का नक्शा फ़ोन में रखा गया (${d}/${t})`,
    noRoute: "इस ट्रक के लिए कोई वैध रास्ता नहीं।",
    offNetwork: (p) => `${p} की सड़कें अभी नक्शे में नहीं हैं। साथी दिल्ली NCR और बेंगलुरु जानता है।`,
    going: (p) => `${p} जा रहे हैं`,
    minutes: "मिनट",
    hr: "घंटे",
    km: "किमी",
    m: "मीटर",
    kmh: "किमी/घं",
    sound: "आवाज़ में रास्ता",
    muted: "आवाज़ बंद",
    north: "उत्तर ऊपर",
    heading: "दिशा ऊपर",
    theme: "नक्शे का रंग",
    themes: { auto: "अपने आप", day: "दिन", night: "रात" },
    gpsAsk: "हाईवे साथी को लोकेशन की अनुमति दीजिए, ताकि वह आपके ट्रक को रास्ता बता सके।", gpsFailed: "फ़ोन GPS शुरू नहीं कर पाया।", allow: "अनुमति दें", retry: "फिर कोशिश करें",
    gps: { waiting: "GPS का इंतज़ार", stale: "GPS सिग्नल नहीं", off_route: "रास्ते से हटे", off_network: "नक्शे की सड़क से बाहर", off: "GPS बंद" },
    resumeTrip: "नेविगेशन फिर शुरू",
    newRoute: "नया रास्ता",
    nowVia: (r, km) => `अब ${r} से · ${km} किमी`,
    saved: "सभी ड्राइवरों के लिए सेव हुआ",
    confirmSave: "आपकी जगह पर सभी ड्राइवरों के लिए सेव होगा।",
    askYes: "हाँ",
    askNo: "नहीं",
    yes: "सेव करें",
    no: "रद्द करें",
    stillThere: "अभी भी है",
    gone: "हट गया",
    thanks: "धन्यवाद",
    hzBy: { driver: "एक ड्राइवर ने बताया", confirmed: (n) => `${n} ड्राइवरों ने पक्का किया`, osm: "OpenStreetMap", sample: "नमूना डेटा" },
    zone: (km, name, win) => `${name} में ${km} किमी (${win})`,
    sample: "नमूना नियम, सरकारी नहीं",
    sign: {
      tag: "अपुष्ट",
      confirmed: "फ़ोटो वाला बोर्ड, पक्का किया गया",
      title: (k) => `${k} का बोर्ड`,
      kinds: { low_clearance: "ऊँचाई सीमा", weight_limit: "वज़न सीमा", axle_limit: "एक्सल भार सीमा", no_entry: "ट्रक प्रवेश निषेध" },
      from: "सड़क की फ़ोटो में दिखा · हमारे नक्शे में नहीं",
      there: "बोर्ड है",
      none: "बोर्ड नहीं",
      photo: "फ़ोटो",
      checking: "सड़क की फ़ोटो में बोर्ड जाँच रहे हैं…",
      paused: "सड़क-फ़ोटो जाँच अभी रुकी है",
      count: (n) => `${n} अपुष्ट बोर्ड`,
    },
    mic: { ready: "माइक दबाकर बोलिए", off: "इस सर्वर पर आवाज़ बंद है। जवाब सुनने के लिए माइक दबाइए।", live: "सुन रहा हूँ… बंद करने के लिए दबाइए", loud: "जवाब पढ़कर सुना रहा हूँ", quiet: "जवाब सुनने के लिए माइक दबाइए" },
  },
  ta: {
    search: "இங்கே தேடுங்கள்",
    whereTo: "எங்கே போக வேண்டும்?",
    searchPlace: "ஊர், பகுதி அல்லது இடத்தைத் தேடுங்கள்",
    noPlace: "இடம் கிடைக்கவில்லை. வேறு எழுத்துப்பிழையில் முயலுங்கள்.",
    yourLocation: "உங்கள் இடம்",
    start: "தொடங்கு",
    resume: "தொடரவும்",
    pause: "நிறுத்து",
    paused: "நிறுத்தப்பட்டது",
    steps: "திருப்பங்கள்",
    fastest: "உங்கள் லாரிக்கு வேகமான வழி",
    avoids: (r) => `${r} தவிர்த்து`,
    via: (r) => `${r} வழியாக`,
    same: "அதே நேரம்",
    slower: (m) => `${m} நிமிடம் அதிகம்`,
    toll: (km) => `சுங்கம் · ${km} கி.மீ.`,
    fits: "உங்கள் லாரி போகலாம்",
    reportsOn: (n) => `இந்த வழியில் ${n} புகார்கள்`,
    then: "பிறகு",
    recentre: "மையப்படுத்து",
    arrive: "சேரும் நேரம்",
    arrived: "நீங்கள் சேர்ந்துவிட்டீர்கள்",
    done: "சரி",
    end: "முடி",
    endTrip: "வழிகாட்டலை நிறுத்தவா?",
    endYes: "நிறுத்து",
    endNo: "தொடர்ந்து ஓட்டு",
    report: "புகார்",
    reportTitle: "நீங்கள் பார்ப்பதைச் சொல்லுங்கள்",
    reportHint: "அல்லது சொல்லுங்கள்: “இங்கே தாழ்வான பாலம்”.",
    held: "தடைக்கு முன் நின்றது",
    heldSub: "சாத்தி வேறு வழி தேடுகிறது",
    cantPass: "உங்கள் லாரி போக முடியாது",
    truckFits: "உங்கள் லாரி போகலாம்",
    ahead: "உங்கள் வழியில் முன்னால்",
    nothingAhead: "முன்னால் புகார் இல்லை",
    offline: "இணையம் இல்லை. வரைபடமும் வழியும் போனில் உள்ளன.",
    mapSaved: (d, t) => `இந்த வழியின் வரைபடம் போனில் சேமிக்கப்பட்டது (${d}/${t})`,
    noRoute: "இந்த லாரிக்கு சட்டப்படி வழி இல்லை.",
    offNetwork: (p) => `${p} சாலைகள் இன்னும் வரைபடத்தில் இல்லை. சாத்திக்கு டெல்லி NCR, பெங்களூரு தெரியும்.`,
    going: (p) => `${p} செல்கிறோம்`,
    minutes: "நிமி",
    hr: "மணி",
    km: "கி.மீ.",
    m: "மீ",
    kmh: "கி.மீ/ம",
    sound: "குரல் வழிகாட்டல்",
    muted: "குரல் அணைக்கப்பட்டது",
    north: "வடக்கு மேலே",
    heading: "திசை மேலே",
    theme: "வரைபட நிறம்",
    themes: { auto: "தானாக", day: "பகல்", night: "இரவு" },
    gpsAsk: "உங்கள் லாரிக்கு வழிகாட்ட ஹைவே சாத்திக்கு இருப்பிட அனுமதி கொடுங்கள்.", gpsFailed: "போனால் GPS தொடங்க முடியவில்லை.", allow: "அனுமதி", retry: "மீண்டும் முயல்",
    gps: { waiting: "GPS காத்திருக்கிறது", stale: "GPS சிக்னல் இல்லை", off_route: "வழியை விட்டு விலகினீர்கள்", off_network: "வரைபடச் சாலைக்கு வெளியே", off: "GPS அணைப்பு" },
    resumeTrip: "வழிகாட்டல் தொடர்கிறது",
    newRoute: "புதிய வழி",
    nowVia: (r, km) => `இப்போது ${r} வழியாக · ${km} கி.மீ.`,
    saved: "எல்லா ஓட்டுநர்களுக்கும் சேமிக்கப்பட்டது",
    confirmSave: "உங்கள் இடத்தில் எல்லா ஓட்டுநர்களுக்கும் சேமிக்கப்படும்.",
    askYes: "ஆம்",
    askNo: "இல்லை",
    yes: "சேமி",
    no: "ரத்து",
    stillThere: "இன்னும் உள்ளது",
    gone: "இல்லை",
    thanks: "நன்றி",
    hzBy: { driver: "ஒரு ஓட்டுநர் சொன்னது", confirmed: (n) => `${n} ஓட்டுநர்கள் உறுதி செய்தனர்`, osm: "OpenStreetMap", sample: "மாதிரி தரவு" },
    zone: (km, name, win) => `${name} உள்ளே ${km} கி.மீ. (${win})`,
    sample: "மாதிரி விதி, அதிகாரப்பூர்வமல்ல",
    sign: {
      tag: "உறுதியாகவில்லை",
      confirmed: "புகைப்படப் பலகை, உறுதி செய்யப்பட்டது",
      title: (k) => `${k} பலகை`,
      kinds: { low_clearance: "உயர வரம்பு", weight_limit: "எடை வரம்பு", axle_limit: "அச்சு எடை வரம்பு", no_entry: "லாரி தடை" },
      from: "சாலைப் புகைப்படத்தில் தெரிந்தது · எங்கள் வரைபடத்தில் இல்லை",
      there: "பலகை இருக்கு",
      none: "பலகை இல்லை",
      photo: "படம்",
      checking: "சாலைப் புகைப்படங்களில் பலகைகளைச் சரிபார்க்கிறோம்…",
      paused: "சாலைப் புகைப்பட சோதனை இப்போது நிறுத்தப்பட்டுள்ளது",
      count: (n) => `${n} உறுதியாகாத பலகை`,
    },
    mic: { ready: "மைக்கைத் தட்டிப் பேசுங்கள்", off: "இந்த சர்வரில் குரல் இல்லை. பதில்களைக் கேட்க மைக்கைத் தட்டுங்கள்.", live: "கேட்கிறேன்… முடிக்கத் தட்டுங்கள்", loud: "பதில்களைப் படித்துச் சொல்கிறேன்", quiet: "பதில்களைக் கேட்க மைக்கைத் தட்டுங்கள்" },
  },
  kn: {
    search: "ಇಲ್ಲಿ ಹುಡುಕಿ",
    whereTo: "ಎಲ್ಲಿಗೆ ಹೋಗಬೇಕು?",
    searchPlace: "ಊರು, ಪ್ರದೇಶ ಅಥವಾ ಸ್ಥಳ ಹುಡುಕಿ",
    noPlace: "ಸ್ಥಳ ಸಿಗಲಿಲ್ಲ. ಬೇರೆ ಕಾಗುಣಿತ ಪ್ರಯತ್ನಿಸಿ.",
    yourLocation: "ನಿಮ್ಮ ಸ್ಥಳ",
    start: "ಪ್ರಾರಂಭಿಸಿ",
    resume: "ಮುಂದುವರಿಸಿ",
    pause: "ನಿಲ್ಲಿಸಿ",
    paused: "ನಿಲ್ಲಿಸಲಾಗಿದೆ",
    steps: "ತಿರುವುಗಳು",
    fastest: "ನಿಮ್ಮ ಲಾರಿಗೆ ವೇಗದ ದಾರಿ",
    avoids: (r) => `${r} ತಪ್ಪಿಸಿ`,
    via: (r) => `${r} ಮೂಲಕ`,
    same: "ಅದೇ ಸಮಯ",
    slower: (m) => `${m} ನಿಮಿಷ ಹೆಚ್ಚು`,
    toll: (km) => `ಟೋಲ್ · ${km} ಕಿ.ಮೀ.`,
    fits: "ನಿಮ್ಮ ಲಾರಿ ಹೋಗಬಹುದು",
    reportsOn: (n) => `ಈ ದಾರಿಯಲ್ಲಿ ${n} ವರದಿಗಳು`,
    then: "ನಂತರ",
    recentre: "ಮಧ್ಯಕ್ಕೆ ತನ್ನಿ",
    arrive: "ತಲುಪುವ ಸಮಯ",
    arrived: "ನೀವು ತಲುಪಿದ್ದೀರಿ",
    done: "ಸರಿ",
    end: "ಮುಗಿಸಿ",
    endTrip: "ನ್ಯಾವಿಗೇಶನ್ ನಿಲ್ಲಿಸಬೇಕೆ?",
    endYes: "ನಿಲ್ಲಿಸಿ",
    endNo: "ಮುಂದೆ ಸಾಗಿ",
    report: "ವರದಿ",
    reportTitle: "ನೀವು ನೋಡುವುದನ್ನು ತಿಳಿಸಿ",
    reportHint: "ಅಥವಾ ಹೇಳಿ: “ಇಲ್ಲಿ ಕಡಿಮೆ ಎತ್ತರದ ಸೇತುವೆ ಇದೆ”.",
    held: "ನಿರ್ಬಂಧದ ಮೊದಲು ನಿಂತಿದೆ",
    heldSub: "ಸಾಥಿ ಬೇರೆ ದಾರಿ ಹುಡುಕುತ್ತಿದೆ",
    cantPass: "ನಿಮ್ಮ ಲಾರಿ ಹೋಗಲಾಗದು",
    truckFits: "ನಿಮ್ಮ ಲಾರಿ ಹೋಗಬಹುದು",
    ahead: "ನಿಮ್ಮ ದಾರಿಯಲ್ಲಿ ಮುಂದೆ",
    nothingAhead: "ಮುಂದೆ ಯಾವ ವರದಿಯೂ ಇಲ್ಲ",
    offline: "ಇಂಟರ್ನೆಟ್ ಇಲ್ಲ. ನಕ್ಷೆ ಮತ್ತು ದಾರಿ ಫೋನಿನಲ್ಲಿದೆ.",
    mapSaved: (d, t) => `ಈ ದಾರಿಯ ನಕ್ಷೆ ಫೋನಿನಲ್ಲಿ ಉಳಿಸಲಾಗಿದೆ (${d}/${t})`,
    noRoute: "ಈ ಲಾರಿಗೆ ಕಾನೂನುಬದ್ಧ ದಾರಿ ಇಲ್ಲ.",
    offNetwork: (p) => `${p} ರಸ್ತೆಗಳು ಇನ್ನೂ ನಕ್ಷೆಯಲ್ಲಿ ಇಲ್ಲ. ಸಾಥಿಗೆ ದೆಹಲಿ NCR ಮತ್ತು ಬೆಂಗಳೂರು ಗೊತ್ತು.`,
    going: (p) => `${p} ಕಡೆಗೆ ಹೋಗುತ್ತಿದ್ದೇವೆ`,
    minutes: "ನಿಮಿ",
    hr: "ಗಂ",
    km: "ಕಿ.ಮೀ.",
    m: "ಮೀ",
    kmh: "ಕಿ.ಮೀ/ಗಂ",
    sound: "ಧ್ವನಿ ಮಾರ್ಗದರ್ಶನ",
    muted: "ಧ್ವನಿ ಆಫ್",
    north: "ಉತ್ತರ ಮೇಲೆ",
    heading: "ದಿಕ್ಕು ಮೇಲೆ",
    theme: "ನಕ್ಷೆಯ ಬಣ್ಣ",
    themes: { auto: "ಸ್ವಯಂ", day: "ಹಗಲು", night: "ರಾತ್ರಿ" },
    gpsAsk: "ನಿಮ್ಮ ಲಾರಿಗೆ ದಾರಿ ತೋರಿಸಲು ಹೈವೇ ಸಾಥಿಗೆ ಸ್ಥಳದ ಅನುಮತಿ ನೀಡಿ.", gpsFailed: "ಫೋನ್ GPS ಪ್ರಾರಂಭಿಸಲು ಆಗಲಿಲ್ಲ.", allow: "ಅನುಮತಿಸಿ", retry: "ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ",
    gps: { waiting: "GPS ಗಾಗಿ ಕಾಯುತ್ತಿದೆ", stale: "GPS ಸಿಗ್ನಲ್ ಇಲ್ಲ", off_route: "ದಾರಿ ತಪ್ಪಿದೆ", off_network: "ನಕ್ಷೆಯ ರಸ್ತೆಯಿಂದ ಹೊರಗೆ", off: "GPS ಆಫ್" },
    resumeTrip: "ನ್ಯಾವಿಗೇಶನ್ ಮುಂದುವರಿದಿದೆ",
    newRoute: "ಹೊಸ ದಾರಿ",
    nowVia: (r, km) => `ಈಗ ${r} ಮೂಲಕ · ${km} ಕಿ.ಮೀ.`,
    saved: "ಎಲ್ಲಾ ಚಾಲಕರಿಗಾಗಿ ಉಳಿಸಲಾಗಿದೆ",
    confirmSave: "ನಿಮ್ಮ ಸ್ಥಳದಲ್ಲಿ ಎಲ್ಲಾ ಚಾಲಕರಿಗಾಗಿ ಉಳಿಸಲಾಗುತ್ತದೆ.",
    askYes: "ಹೌದು",
    askNo: "ಇಲ್ಲ",
    yes: "ಉಳಿಸಿ",
    no: "ರದ್ದು",
    stillThere: "ಇನ್ನೂ ಇದೆ",
    gone: "ಇಲ್ಲ",
    thanks: "ಧನ್ಯವಾದ",
    hzBy: { driver: "ಒಬ್ಬ ಚಾಲಕ ವರದಿ ಮಾಡಿದ್ದಾರೆ", confirmed: (n) => `${n} ಚಾಲಕರು ದೃಢಪಡಿಸಿದ್ದಾರೆ`, osm: "OpenStreetMap", sample: "ಮಾದರಿ ದತ್ತಾಂಶ" },
    zone: (km, name, win) => `${name} ಒಳಗೆ ${km} ಕಿ.ಮೀ. (${win})`,
    sample: "ಮಾದರಿ ನಿಯಮ, ಅಧಿಕೃತವಲ್ಲ",
    sign: {
      tag: "ಖಚಿತವಾಗಿಲ್ಲ",
      confirmed: "ಫೋಟೋದ ಫಲಕ, ಖಚಿತಪಡಿಸಲಾಗಿದೆ",
      title: (k) => `${k} ಫಲಕ`,
      kinds: { low_clearance: "ಎತ್ತರ ಮಿತಿ", weight_limit: "ತೂಕ ಮಿತಿ", axle_limit: "ಆಕ್ಸಲ್ ತೂಕ ಮಿತಿ", no_entry: "ಲಾರಿ ನಿಷೇಧ" },
      from: "ರಸ್ತೆ ಫೋಟೋದಲ್ಲಿ ಕಂಡಿದೆ · ನಮ್ಮ ನಕ್ಷೆಯಲ್ಲಿ ಇಲ್ಲ",
      there: "ಫಲಕ ಇದೆ",
      none: "ಫಲಕ ಇಲ್ಲ",
      photo: "ಫೋಟೋ",
      checking: "ರಸ್ತೆ ಫೋಟೋಗಳಲ್ಲಿ ಫಲಕಗಳನ್ನು ಪರಿಶೀಲಿಸುತ್ತಿದ್ದೇವೆ…",
      paused: "ರಸ್ತೆ ಫೋಟೋ ಪರಿಶೀಲನೆ ಸದ್ಯ ನಿಂತಿದೆ",
      count: (n) => `${n} ಖಚಿತವಾಗದ ಫಲಕ`,
    },
    mic: { ready: "ಮೈಕ್ ಒತ್ತಿ ಮಾತನಾಡಿ", off: "ಈ ಸರ್ವರ್‌ನಲ್ಲಿ ಧ್ವನಿ ಆಫ್ ಆಗಿದೆ. ಉತ್ತರ ಕೇಳಲು ಮೈಕ್ ಒತ್ತಿ.", live: "ಕೇಳುತ್ತಿದ್ದೇನೆ… ಮುಗಿಸಲು ಒತ್ತಿ", loud: "ಉತ್ತರಗಳನ್ನು ಓದಿ ಹೇಳುತ್ತಿದ್ದೇನೆ", quiet: "ಉತ್ತರ ಕೇಳಲು ಮೈಕ್ ಒತ್ತಿ" },
  },
};

// ── turn instructions ────────────────────────────────────────────────────

const ACTION = {
  en: {
    "turn left": "Turn left", "turn right": "Turn right", "turn slight left": "Slight left", "turn slight right": "Slight right",
    "turn sharp left": "Sharp left", "turn sharp right": "Sharp right", "turn uturn": "Make a U-turn", "turn straight": "Continue straight",
    continue: "Continue", "fork left": "Keep left", "fork right": "Keep right", "ramp left": "Take the ramp on the left", "ramp right": "Take the ramp on the right",
    merge: "Merge", depart: "Head", arrive: "Arrive at your destination",
  },
  hi: {
    "turn left": "बाएँ मुड़ें", "turn right": "दाएँ मुड़ें", "turn slight left": "हल्का बाएँ मुड़ें", "turn slight right": "हल्का दाएँ मुड़ें",
    "turn sharp left": "तेज़ बाएँ मुड़ें", "turn sharp right": "तेज़ दाएँ मुड़ें", "turn uturn": "यू-टर्न लें", "turn straight": "सीधे चलते रहें",
    continue: "सीधे चलते रहें", "fork left": "बाएँ रहें", "fork right": "दाएँ रहें", "ramp left": "बाईं ओर का रैंप लें", "ramp right": "दाईं ओर का रैंप लें",
    merge: "मिल जाएँ", depart: "चलें", arrive: "आप मंज़िल पर पहुँच जाएँगे",
  },
  ta: {
    "turn left": "இடது பக்கம் திரும்புங்கள்", "turn right": "வலது பக்கம் திரும்புங்கள்", "turn slight left": "சற்று இடது பக்கம் திரும்புங்கள்", "turn slight right": "சற்று வலது பக்கம் திரும்புங்கள்",
    "turn sharp left": "கூர்மையாக இடது பக்கம் திரும்புங்கள்", "turn sharp right": "கூர்மையாக வலது பக்கம் திரும்புங்கள்", "turn uturn": "யூ-டர்ன் எடுங்கள்", "turn straight": "நேராகச் செல்லுங்கள்",
    continue: "நேராகச் செல்லுங்கள்", "fork left": "இடது பக்கம் இருங்கள்", "fork right": "வலது பக்கம் இருங்கள்", "ramp left": "இடது பக்க சாய்வுப் பாதையில் செல்லுங்கள்", "ramp right": "வலது பக்க சாய்வுப் பாதையில் செல்லுங்கள்",
    merge: "இணையுங்கள்", depart: "புறப்படுங்கள்", arrive: "நீங்கள் சேருமிடத்தை அடைவீர்கள்",
  },
  kn: {
    "turn left": "ಎಡಕ್ಕೆ ತಿರುಗಿ", "turn right": "ಬಲಕ್ಕೆ ತಿರುಗಿ", "turn slight left": "ಸ್ವಲ್ಪ ಎಡಕ್ಕೆ ತಿರುಗಿ", "turn slight right": "ಸ್ವಲ್ಪ ಬಲಕ್ಕೆ ತಿರುಗಿ",
    "turn sharp left": "ತೀಕ್ಷ್ಣವಾಗಿ ಎಡಕ್ಕೆ ತಿರುಗಿ", "turn sharp right": "ತೀಕ್ಷ್ಣವಾಗಿ ಬಲಕ್ಕೆ ತಿರುಗಿ", "turn uturn": "ಯು-ಟರ್ನ್ ತೆಗೆದುಕೊಳ್ಳಿ", "turn straight": "ನೇರವಾಗಿ ಮುಂದುವರಿಯಿರಿ",
    continue: "ನೇರವಾಗಿ ಮುಂದುವರಿಯಿರಿ", "fork left": "ಎಡಭಾಗದಲ್ಲಿ ಇರಿ", "fork right": "ಬಲಭಾಗದಲ್ಲಿ ಇರಿ", "ramp left": "ಎಡಗಡೆಯ ರ‍್ಯಾಂಪ್ ತೆಗೆದುಕೊಳ್ಳಿ", "ramp right": "ಬಲಗಡೆಯ ರ‍್ಯಾಂಪ್ ತೆಗೆದುಕೊಳ್ಳಿ",
    merge: "ಸೇರಿಕೊಳ್ಳಿ", depart: "ಹೊರಡಿ", arrive: "ನೀವು ಗಮ್ಯಸ್ಥಾನ ತಲುಪುತ್ತೀರಿ",
  },
};

// "onto <road>" in each language: the road goes before the verb in Hindi, Tamil and Kannada.
const ONTO = {
  en: (act, road) => `${act} onto ${road}`,
  hi: (act, road) => `${road} पर ${act}`,
  ta: (act, road) => `${road} நோக்கி ${act}`,
  kn: (act, road) => `${road} ಕಡೆಗೆ ${act}`,
};
const COMPASS = {
  en: ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"],
  hi: ["उत्तर", "उत्तर-पूर्व", "पूर्व", "दक्षिण-पूर्व", "दक्षिण", "दक्षिण-पश्चिम", "पश्चिम", "उत्तर-पश्चिम"],
  ta: ["வடக்கு", "வடகிழக்கு", "கிழக்கு", "தென்கிழக்கு", "தெற்கு", "தென்மேற்கு", "மேற்கு", "வடமேற்கு"],
  kn: ["ಉತ್ತರ", "ಈಶಾನ್ಯ", "ಪೂರ್ವ", "ಆಗ್ನೇಯ", "ದಕ್ಷಿಣ", "ನೈಋತ್ಯ", "ಪಶ್ಚಿಮ", "ವಾಯುವ್ಯ"],
};
const HEAD = {
  en: (dir, road) => `Head ${dir}${road ? ` on ${road}` : ""}`,
  hi: (dir, road) => `${dir} की ओर${road ? ` ${road} पर` : ""} चलें`,
  ta: (dir, road) => `${road ? `${road} வழியாக ` : ""}${dir} நோக்கிச் செல்லுங்கள்`,
  kn: (dir, road) => `${road ? `${road} ಮೂಲಕ ` : ""}${dir} ದಿಕ್ಕಿಗೆ ಹೊರಡಿ`,
};
const IN_DIST = {
  en: (d) => `In ${d}, `,
  hi: (d) => `${d} बाद `,
  ta: (d) => `${d} தூரத்தில் `,
  kn: (d) => `${d} ನಂತರ `,
};
const SPOKEN_UNITS = {
  en: { m: "metres", km: "kilometres", k1: "1 kilometre" },
  hi: { m: "मीटर", km: "किलोमीटर", k1: "1 किलोमीटर" },
  ta: { m: "மீட்டர்", km: "கிலோமீட்டர்", k1: "1 கிலோமீட்டர்" },
  kn: { m: "ಮೀಟರ್", km: "ಕಿಲೋಮೀಟರ್", k1: "1 ಕಿಲೋಮೀಟರ್" },
};

function actionKey(step) {
  const side = step.mod.includes("left") ? "left" : "right";
  if (step.type === "turn") return `turn ${step.mod}`;
  if (step.type === "fork") return `fork ${side}`;
  if (step.type === "ramp") return `ramp ${side}`;
  return step.type;
}

/** The instruction for a step, as written on the banner: "Turn left onto Hosur Road". */
export function instruction(step, lang, dest = "") {
  const L = ACTION[lang] ? lang : "en";
  if (!step) return "";
  if (step.type === "depart") {
    const dir = COMPASS[L][Math.round(((step.bearing ?? 0) % 360) / 45) % 8];
    return HEAD[L](dir, step.road);
  }
  if (step.type === "arrive") return dest ? `${ACTION[L].arrive}: ${dest}` : ACTION[L].arrive;
  const act = ACTION[L][actionKey(step)] || ACTION[L]["turn straight"];
  if (!step.road) return act;
  if (step.type === "ramp" && L === "en") return `${act} to ${step.road}`;
  return ONTO[L](act, step.road);
}

/** Distance as shown on screen: "300 m", "1.2 km", "12 km". */
export function fmtDist(km, lang) {
  const u = UI[lang] || UI.en;
  if (km < 1) {
    const m = km < 0.1 ? Math.max(10, Math.round((km * 1000) / 10) * 10) : Math.round((km * 1000) / 50) * 50;
    return `${m} ${u.m}`;
  }
  return `${km < 10 ? km.toFixed(1) : Math.round(km)} ${u.km}`;
}

/** Distance as spoken: "500 metres", "2 kilometres". */
function spokenDist(km, lang) {
  const u = SPOKEN_UNITS[lang] || SPOKEN_UNITS.en;
  if (km < 0.95) return `${Math.round((km * 1000) / 50) * 50 || 50} ${u.m}`;
  const k = Math.round(km * 2) / 2;
  return k === 1 ? u.k1 : `${k} ${u.km}`;
}

/** A spoken prompt: "In 500 metres, turn left onto Hosur Road" (or, when close, just the turn). */
export function prompt(step, km, lang, dest = "") {
  const L = ACTION[lang] ? lang : "en";
  const text = instruction(step, L, dest);
  if (km < 0.08) return text;
  return IN_DIST[L](spokenDist(km, L)) + (L === "en" ? text.charAt(0).toLowerCase() + text.slice(1) : text);
}

/** "1 hr 25 min" / "25 min" */
export function fmtDuration(min, lang) {
  const u = UI[lang] || UI.en;
  min = Math.max(0, Math.round(min));
  if (min < 60) return `${min} ${u.minutes}`;
  const h = Math.floor(min / 60);
  const m = min % 60;
  return m ? `${h} ${u.hr} ${m} ${u.minutes}` : `${h} ${u.hr}`;
}

export function fmtClock(minFromNow) {
  return new Date(Date.now() + minFromNow * 60000).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });
}

/** The arrow for a step, as an SVG drawn for this app (white on the banner). */
export function arrowSvg(step, size = 48) {
  const t = step?.type || "turn";
  const mod = step?.mod || "straight";
  const left = mod.includes("left");
  // Paths are drawn for a right-hand turn and mirrored for left.
  let path;
  if (t === "arrive") {
    return `<svg width="${size}" height="${size}" viewBox="0 0 48 48" aria-hidden="true"><path d="M24 4c-7.7 0-14 6.1-14 13.7C10 28 24 44 24 44s14-16 14-26.3C38 10.1 31.7 4 24 4Z" fill="currentColor"/><circle cx="24" cy="18" r="5.5" fill="var(--arrow-bg, #0b6e4f)"/></svg>`;
  }
  if (mod === "uturn") path = "M30 44V20a8 8 0 0 0-16 0v10";
  else if (mod === "straight" || t === "depart" || t === "continue") path = "M24 44V8";
  else if (mod.startsWith("slight")) path = "M18 44V30l16-18";
  else if (mod.startsWith("sharp")) path = "M16 44V12l18 20";
  else path = "M16 44V24a6 6 0 0 1 6-6h14";
  // Arrow heads at the end of each path.
  const heads = {
    "M30 44V20a8 8 0 0 0-16 0v10": "M7 25l7 9 7-9",
    "M24 44V8": "M15 16l9-10 9 10",
    "M18 44V30l16-18": "M22 12h12v12",
    "M16 44V12l18 20": "M24 32h10V22",
    "M16 44V24a6 6 0 0 1 6-6h14": "M29 10l8 8-8 8",
  };
  const flip = left && mod !== "uturn" ? ' transform="translate(48 0) scale(-1 1)"' : mod === "uturn" && !left ? ' transform="translate(48 0) scale(-1 1)"' : "";
  const mergeDash = t === "merge" ? `<path d="M36 44V30" stroke="currentColor" stroke-width="4" stroke-linecap="round" opacity=".45"/>` : "";
  return `<svg width="${size}" height="${size}" viewBox="0 0 48 48" aria-hidden="true"><g${flip} fill="none" stroke="currentColor" stroke-width="5" stroke-linecap="round" stroke-linejoin="round">${mergeDash}<path d="${path}"/><path d="${heads[path]}"/></g></svg>`;
}
