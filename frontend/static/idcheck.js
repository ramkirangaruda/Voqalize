// Driver photo checks on the driver screen: consent, enrolment, and the random checks.
//
// Self-contained: it adds its own panel and a "Photo checks" row to the menu, and talks only to
// /api/identity/... The driver screen gives it the truck, the language and its voice through
// window.SaathiDriver.
//
// Safety: nothing here opens while the truck moves. The server says whether the truck has been
// standing still (real GPS) or is paused (simulation); on the phone the app's own GPS speed is
// checked as well, every second while the camera is open, and the camera closes at once if
// the truck starts moving.
import { chime } from "./map.js?v=8";

const MOVING_MS = 2.2; // about 8 km/h: above this the panel closes and the camera stops
const POLL_MS = 8000;
const POLL_FAST_MS = 2000;

const T = {
  en: {
    consentTitle: "Photo checks for this truck",
    consentLines: (d) => [
      `Your fleet owner wants to be sure that ${d} is the one driving this truck.`,
      "Now and then, only when the truck is stopped, Saathi asks you to look at the phone camera for two quick photos.",
      "The photos are compared with your enrolment photo on the Highway Saathi server, not by any other company. Your owner sees a photo only when it does not clearly match.",
      (r) => `Photos that match are deleted after ${r.match_hours} hours, others after ${r.other_days} days. Your enrolment photo stays until you or your owner removes it.`,
      "You can say no, or stop later from the menu. Your owner will see that you said no.",
    ],
    agree: "I agree",
    no: "No",
    later: "Later",
    enrolTitle: "Your enrolment photo",
    enrolSub: "Three photos, so Saathi knows your face. Your fleet owner approves them.",
    enrolSteps: ["Look straight at the camera", "Turn your head a little to your left", "Turn your head a little to your right"],
    start: "Start",
    sending: "Sending…",
    enrolDone: "Done. Your fleet owner will approve your photo.",
    checkTitle: "Photo check",
    checkSay: "Photo check. Please look at the phone camera.",
    lookStraight: "Look at the camera",
    turn: { left: "Now turn your head a little to your LEFT", right: "Now turn your head a little to your RIGHT" },
    thanks: "Thank you. Drive safe.",
    moving: "The truck is moving. We'll ask again at your next stop.",
    noCamera: "Saathi cannot open the camera. Allow the camera for Highway Saathi in the phone's settings.",
    retry: {
      too_dark: "Too dark. Switch on the cabin light and try again.",
      too_small: "Hold the phone closer to your face.",
      blurry: "The photo was blurred. Hold the phone still.",
      no_face: "Your face was not seen. Look at the camera.",
      bad_image: "That photo did not work. Try again.",
      no_head_turn: "Please turn your head a little more for the second photo.",
      not_same_person: "The photos look like different people. Only the driver should be in front of the camera.",
      more_than_one_face: "Only one person in front of the camera, please.",
      no_consent: "Please agree to photo checks first.",
      error: "Could not send. Check the network and try again.",
    },
    tryAgain: "Try again",
    menuRow: "Photo checks",
    menuState: { given: "On", declined: "Off (you said no)", null: "Not set up" },
    menuStop: "Stop photo checks",
    menuStart: "Set up photo checks",
    enrolPending: "Enrolment photo sent, waiting for approval",
    enrolApproved: "Enrolment photo approved",
  },
  hi: {
    consentTitle: "इस ट्रक के लिए फ़ोटो जाँच",
    consentLines: (d) => [
      `आपके फ़्लीट मालिक यह पक्का करना चाहते हैं कि यह ट्रक ${d} ही चला रहे हैं।`,
      "कभी-कभी, सिर्फ़ जब ट्रक रुका हो, साथी आपसे फ़ोन के कैमरे की ओर देखने को कहेगा, दो छोटी फ़ोटो के लिए।",
      "फ़ोटो की तुलना हाईवे साथी के सर्वर पर आपकी पंजीकरण फ़ोटो से होती है, किसी और कंपनी से नहीं। मालिक को फ़ोटो तभी दिखती है जब वह साफ़ मेल न खाए।",
      (r) => `मेल खाने वाली फ़ोटो ${r.match_hours} घंटे में मिटा दी जाती हैं, बाकी ${r.other_days} दिन में। आपकी पंजीकरण फ़ोटो तब तक रहती है जब तक आप या मालिक उसे न हटाएँ।`,
      "आप मना कर सकते हैं, या बाद में मेन्यू से बंद कर सकते हैं। मालिक को दिखेगा कि आपने मना किया।",
    ],
    agree: "मैं सहमत हूँ",
    no: "नहीं",
    later: "बाद में",
    enrolTitle: "आपकी पंजीकरण फ़ोटो",
    enrolSub: "तीन फ़ोटो, ताकि साथी आपका चेहरा पहचाने। फ़्लीट मालिक इन्हें मंज़ूर करेंगे।",
    enrolSteps: ["सीधे कैमरे की ओर देखिए", "सिर थोड़ा अपनी बाईं ओर घुमाइए", "सिर थोड़ा अपनी दाईं ओर घुमाइए"],
    start: "शुरू करें",
    sending: "भेज रहे हैं…",
    enrolDone: "हो गया। फ़्लीट मालिक आपकी फ़ोटो मंज़ूर करेंगे।",
    checkTitle: "फ़ोटो जाँच",
    checkSay: "फ़ोटो जाँच। कृपया फ़ोन के कैमरे की ओर देखिए।",
    lookStraight: "कैमरे की ओर देखिए",
    turn: { left: "अब सिर थोड़ा अपनी बाईं ओर घुमाइए", right: "अब सिर थोड़ा अपनी दाईं ओर घुमाइए" },
    thanks: "धन्यवाद। सुरक्षित चलाइए।",
    moving: "ट्रक चल रहा है। अगले स्टॉप पर फिर पूछेंगे।",
    noCamera: "साथी कैमरा नहीं खोल पा रहा। फ़ोन की सेटिंग में हाईवे साथी को कैमरे की अनुमति दीजिए।",
    retry: {
      too_dark: "बहुत अँधेरा है। केबिन की लाइट जलाकर फिर से कोशिश कीजिए।",
      too_small: "फ़ोन चेहरे के थोड़ा पास रखिए।",
      blurry: "फ़ोटो धुंधली आई। फ़ोन स्थिर रखिए।",
      no_face: "चेहरा नहीं दिखा। कैमरे की ओर देखिए।",
      bad_image: "फ़ोटो ठीक नहीं आई। फिर से कोशिश कीजिए।",
      no_head_turn: "दूसरी फ़ोटो के लिए सिर थोड़ा और घुमाइए।",
      not_same_person: "फ़ोटो में अलग-अलग लोग लग रहे हैं। कैमरे के सामने सिर्फ़ ड्राइवर रहें।",
      more_than_one_face: "कैमरे के सामने सिर्फ़ एक व्यक्ति रहें।",
      no_consent: "पहले फ़ोटो जाँच के लिए सहमति दीजिए।",
      error: "भेज नहीं पाए। नेटवर्क देखकर फिर से कोशिश कीजिए।",
    },
    tryAgain: "फिर से",
    menuRow: "फ़ोटो जाँच",
    menuState: { given: "चालू", declined: "बंद (आपने मना किया)", null: "सेट नहीं" },
    menuStop: "फ़ोटो जाँच बंद करें",
    menuStart: "फ़ोटो जाँच सेट करें",
    enrolPending: "पंजीकरण फ़ोटो भेजी गई, मंज़ूरी बाकी",
    enrolApproved: "पंजीकरण फ़ोटो मंज़ूर",
  },
  ta: {
    consentTitle: "இந்த லாரிக்கான புகைப்பட சரிபார்ப்பு",
    consentLines: (d) => [
      `இந்த லாரியை ${d} தான் ஓட்டுகிறார் என்பதை உங்கள் உரிமையாளர் உறுதி செய்ய விரும்புகிறார்.`,
      "அவ்வப்போது, லாரி நின்றிருக்கும்போது மட்டும், இரண்டு சிறிய புகைப்படங்களுக்கு போன் கேமராவைப் பார்க்கச் சொல்லும்.",
      "புகைப்படங்கள் ஹைவே சாத்தி சர்வரில் உங்கள் பதிவு புகைப்படத்துடன் ஒப்பிடப்படும், வேறு எந்த நிறுவனத்திடமும் இல்லை. தெளிவாக பொருந்தாதபோது மட்டுமே உரிமையாளர் பார்ப்பார்.",
      (r) => `பொருந்திய புகைப்படங்கள் ${r.match_hours} மணி நேரத்தில், மற்றவை ${r.other_days} நாட்களில் அழிக்கப்படும். நீங்களோ உரிமையாளரோ நீக்கும் வரை பதிவு புகைப்படம் இருக்கும்.`,
      "நீங்கள் மறுக்கலாம், அல்லது பிறகு மெனுவில் நிறுத்தலாம். நீங்கள் மறுத்தது உரிமையாளருக்குத் தெரியும்.",
    ],
    agree: "ஒப்புக்கொள்கிறேன்",
    no: "வேண்டாம்",
    later: "பிறகு",
    enrolTitle: "உங்கள் பதிவு புகைப்படம்",
    enrolSub: "மூன்று புகைப்படங்கள். உரிமையாளர் அவற்றை ஏற்றுக்கொள்வார்.",
    enrolSteps: ["கேமராவை நேராகப் பாருங்கள்", "தலையை சற்று இடது பக்கம் திருப்புங்கள்", "தலையை சற்று வலது பக்கம் திருப்புங்கள்"],
    start: "தொடங்கு",
    sending: "அனுப்புகிறது…",
    enrolDone: "முடிந்தது. உரிமையாளர் உங்கள் புகைப்படத்தை ஏற்றுக்கொள்வார்.",
    checkTitle: "புகைப்பட சரிபார்ப்பு",
    checkSay: "புகைப்பட சரிபார்ப்பு. போன் கேமராவைப் பாருங்கள்.",
    lookStraight: "கேமராவைப் பாருங்கள்",
    turn: { left: "இப்போது தலையை சற்று இடது பக்கம் திருப்புங்கள்", right: "இப்போது தலையை சற்று வலது பக்கம் திருப்புங்கள்" },
    thanks: "நன்றி. பாதுகாப்பாக ஓட்டுங்கள்.",
    moving: "லாரி நகர்கிறது. அடுத்த நிறுத்தத்தில் மீண்டும் கேட்போம்.",
    noCamera: "கேமராவைத் திறக்க முடியவில்லை. போன் அமைப்புகளில் ஹைவே சாத்திக்கு கேமரா அனுமதி கொடுங்கள்.",
    retry: {
      too_dark: "மிகவும் இருட்டு. கேபின் விளக்கை போட்டு மீண்டும் முயலுங்கள்.",
      too_small: "போனை முகத்துக்கு அருகில் வையுங்கள்.",
      blurry: "புகைப்படம் மங்கலாக உள்ளது. போனை அசையாமல் பிடியுங்கள்.",
      no_face: "முகம் தெரியவில்லை. கேமராவைப் பாருங்கள்.",
      bad_image: "புகைப்படம் சரியாக வரவில்லை. மீண்டும் முயலுங்கள்.",
      no_head_turn: "இரண்டாவது புகைப்படத்துக்கு தலையை இன்னும் சற்று திருப்புங்கள்.",
      not_same_person: "புகைப்படங்களில் வெவ்வேறு நபர்கள் போல் தெரிகிறது. ஓட்டுநர் மட்டும் கேமரா முன் இருக்கவும்.",
      more_than_one_face: "கேமரா முன் ஒருவர் மட்டும் இருக்கவும்.",
      no_consent: "முதலில் புகைப்பட சரிபார்ப்புக்கு ஒப்புக்கொள்ளுங்கள்.",
      error: "அனுப்ப முடியவில்லை. நெட்வொர்க்கைப் பார்த்து மீண்டும் முயலுங்கள்.",
    },
    tryAgain: "மீண்டும்",
    menuRow: "புகைப்பட சரிபார்ப்பு",
    menuState: { given: "இயக்கத்தில்", declined: "நிறுத்தம் (நீங்கள் மறுத்தீர்கள்)", null: "அமைக்கவில்லை" },
    menuStop: "புகைப்பட சரிபார்ப்பை நிறுத்து",
    menuStart: "புகைப்பட சரிபார்ப்பை அமை",
    enrolPending: "பதிவு புகைப்படம் அனுப்பப்பட்டது, ஒப்புதலுக்காகக் காத்திருக்கிறது",
    enrolApproved: "பதிவு புகைப்படம் ஏற்கப்பட்டது",
  },
  kn: {
    consentTitle: "ಈ ಲಾರಿಗೆ ಫೋಟೋ ಪರಿಶೀಲನೆ",
    consentLines: (d) => [
      `ಈ ಲಾರಿಯನ್ನು ${d} ಅವರೇ ಓಡಿಸುತ್ತಿದ್ದಾರೆ ಎಂದು ನಿಮ್ಮ ಮಾಲೀಕರು ಖಚಿತಪಡಿಸಿಕೊಳ್ಳಲು ಬಯಸುತ್ತಾರೆ.`,
      "ಆಗಾಗ, ಲಾರಿ ನಿಂತಿರುವಾಗ ಮಾತ್ರ, ಎರಡು ಸಣ್ಣ ಫೋಟೋಗಳಿಗಾಗಿ ಫೋನ್ ಕ್ಯಾಮೆರಾ ನೋಡಲು ಸಾಥಿ ಕೇಳುತ್ತದೆ.",
      "ಫೋಟೋಗಳನ್ನು ಹೈವೇ ಸಾಥಿ ಸರ್ವರ್‌ನಲ್ಲಿ ನಿಮ್ಮ ನೋಂದಣಿ ಫೋಟೋ ಜೊತೆ ಹೋಲಿಸಲಾಗುತ್ತದೆ, ಬೇರೆ ಯಾವ ಕಂಪನಿಯೂ ಅಲ್ಲ. ಸ್ಪಷ್ಟವಾಗಿ ಹೊಂದದಿದ್ದಾಗ ಮಾತ್ರ ಮಾಲೀಕರು ಫೋಟೋ ನೋಡುತ್ತಾರೆ.",
      (r) => `ಹೊಂದಿದ ಫೋಟೋಗಳು ${r.match_hours} ಗಂಟೆಗಳಲ್ಲಿ, ಉಳಿದವು ${r.other_days} ದಿನಗಳಲ್ಲಿ ಅಳಿಸಲ್ಪಡುತ್ತವೆ. ನೀವು ಅಥವಾ ಮಾಲೀಕರು ತೆಗೆಯುವವರೆಗೆ ನೋಂದಣಿ ಫೋಟೋ ಇರುತ್ತದೆ.`,
      "ನೀವು ಬೇಡ ಎನ್ನಬಹುದು, ಅಥವಾ ನಂತರ ಮೆನುವಿನಿಂದ ನಿಲ್ಲಿಸಬಹುದು. ನೀವು ಬೇಡ ಎಂದದ್ದು ಮಾಲೀಕರಿಗೆ ಕಾಣುತ್ತದೆ.",
    ],
    agree: "ಒಪ್ಪುತ್ತೇನೆ",
    no: "ಬೇಡ",
    later: "ನಂತರ",
    enrolTitle: "ನಿಮ್ಮ ನೋಂದಣಿ ಫೋಟೋ",
    enrolSub: "ಮೂರು ಫೋಟೋಗಳು. ನಿಮ್ಮ ಮಾಲೀಕರು ಅವನ್ನು ಅನುಮೋದಿಸುತ್ತಾರೆ.",
    enrolSteps: ["ಕ್ಯಾಮೆರಾವನ್ನು ನೇರವಾಗಿ ನೋಡಿ", "ತಲೆಯನ್ನು ಸ್ವಲ್ಪ ಎಡಕ್ಕೆ ತಿರುಗಿಸಿ", "ತಲೆಯನ್ನು ಸ್ವಲ್ಪ ಬಲಕ್ಕೆ ತಿರುಗಿಸಿ"],
    start: "ಪ್ರಾರಂಭಿಸಿ",
    sending: "ಕಳುಹಿಸುತ್ತಿದೆ…",
    enrolDone: "ಆಯಿತು. ನಿಮ್ಮ ಮಾಲೀಕರು ಫೋಟೋವನ್ನು ಅನುಮೋದಿಸುತ್ತಾರೆ.",
    checkTitle: "ಫೋಟೋ ಪರಿಶೀಲನೆ",
    checkSay: "ಫೋಟೋ ಪರಿಶೀಲನೆ. ದಯವಿಟ್ಟು ಫೋನ್ ಕ್ಯಾಮೆರಾ ನೋಡಿ.",
    lookStraight: "ಕ್ಯಾಮೆರಾ ನೋಡಿ",
    turn: { left: "ಈಗ ತಲೆಯನ್ನು ಸ್ವಲ್ಪ ಎಡಕ್ಕೆ ತಿರುಗಿಸಿ", right: "ಈಗ ತಲೆಯನ್ನು ಸ್ವಲ್ಪ ಬಲಕ್ಕೆ ತಿರುಗಿಸಿ" },
    thanks: "ಧನ್ಯವಾದ. ಸುರಕ್ಷಿತವಾಗಿ ಓಡಿಸಿ.",
    moving: "ಲಾರಿ ಚಲಿಸುತ್ತಿದೆ. ಮುಂದಿನ ನಿಲುಗಡೆಯಲ್ಲಿ ಮತ್ತೆ ಕೇಳುತ್ತೇವೆ.",
    noCamera: "ಕ್ಯಾಮೆರಾ ತೆರೆಯಲಾಗುತ್ತಿಲ್ಲ. ಫೋನ್ ಸೆಟ್ಟಿಂಗ್‌ನಲ್ಲಿ ಹೈವೇ ಸಾಥಿಗೆ ಕ್ಯಾಮೆರಾ ಅನುಮತಿ ಕೊಡಿ.",
    retry: {
      too_dark: "ತುಂಬಾ ಕತ್ತಲು. ಕ್ಯಾಬಿನ್ ಲೈಟ್ ಹಾಕಿ ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
      too_small: "ಫೋನನ್ನು ಮುಖಕ್ಕೆ ಹತ್ತಿರ ಹಿಡಿಯಿರಿ.",
      blurry: "ಫೋಟೋ ಮಸುಕಾಗಿದೆ. ಫೋನನ್ನು ಅಲುಗಾಡದಂತೆ ಹಿಡಿಯಿರಿ.",
      no_face: "ಮುಖ ಕಾಣಲಿಲ್ಲ. ಕ್ಯಾಮೆರಾ ನೋಡಿ.",
      bad_image: "ಫೋಟೋ ಸರಿಯಾಗಿ ಬರಲಿಲ್ಲ. ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
      no_head_turn: "ಎರಡನೇ ಫೋಟೋಗೆ ತಲೆಯನ್ನು ಇನ್ನೂ ಸ್ವಲ್ಪ ತಿರುಗಿಸಿ.",
      not_same_person: "ಫೋಟೋಗಳಲ್ಲಿ ಬೇರೆ ಬೇರೆ ಜನರಂತೆ ಕಾಣುತ್ತದೆ. ಕ್ಯಾಮೆರಾ ಮುಂದೆ ಚಾಲಕರು ಮಾತ್ರ ಇರಲಿ.",
      more_than_one_face: "ಕ್ಯಾಮೆರಾ ಮುಂದೆ ಒಬ್ಬರು ಮಾತ್ರ ಇರಲಿ.",
      no_consent: "ಮೊದಲು ಫೋಟೋ ಪರಿಶೀಲನೆಗೆ ಒಪ್ಪಿಗೆ ಕೊಡಿ.",
      error: "ಕಳುಹಿಸಲಾಗಲಿಲ್ಲ. ನೆಟ್‌ವರ್ಕ್ ನೋಡಿ ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ.",
    },
    tryAgain: "ಮತ್ತೆ",
    menuRow: "ಫೋಟೋ ಪರಿಶೀಲನೆ",
    menuState: { given: "ಚಾಲೂ", declined: "ನಿಲ್ಲಿಸಲಾಗಿದೆ (ನೀವು ಬೇಡ ಎಂದಿರಿ)", null: "ಸೆಟ್ ಮಾಡಿಲ್ಲ" },
    menuStop: "ಫೋಟೋ ಪರಿಶೀಲನೆ ನಿಲ್ಲಿಸಿ",
    menuStart: "ಫೋಟೋ ಪರಿಶೀಲನೆ ಸೆಟ್ ಮಾಡಿ",
    enrolPending: "ನೋಂದಣಿ ಫೋಟೋ ಕಳುಹಿಸಲಾಗಿದೆ, ಅನುಮೋದನೆ ಬಾಕಿ",
    enrolApproved: "ನೋಂದಣಿ ಫೋಟೋ ಅನುಮೋದಿಸಲಾಗಿದೆ",
  },
};

const ctx = await waitFor(() => window.SaathiDriver);
const truckId = ctx.truckId;
const L = () => T[ctx.lang()] || T.en;
const said = (window.__idSaid = []); // what the photo check said, for tests

const local = {
  get: (k) => {
    try {
      return localStorage.getItem(k);
    } catch {
      return null;
    }
  },
  set: (k, v) => {
    try {
      localStorage.setItem(k, v);
    } catch {}
  },
};
const LATER_KEY = `saathi-idc-later-${truckId}`;

let view = null;
let busy = false; // a camera flow is on screen
let stream = null;

// ── the panel ─────────────────────────────────────────────────────────────
const root = document.createElement("div");
root.className = "idc";
root.id = "idcheck";
root.hidden = true;
root.innerHTML = `<div class="idc-card" role="dialog" aria-modal="true" aria-labelledby="idcTitle">
  <div class="idc-title" id="idcTitle"></div>
  <div class="idc-body" id="idcBody"></div>
  <div class="idc-cam" id="idcCam" hidden>
    <video id="idcVideo" playsinline muted autoplay></video>
    <div class="idc-oval" aria-hidden="true"></div>
    <div class="idc-count" id="idcCount"></div>
  </div>
  <div class="idc-say" id="idcSay" aria-live="assertive"></div>
  <div class="idc-btns" id="idcBtns"></div>
</div>`;
document.body.appendChild(root);
const $ = (id) => document.getElementById(id);

function show(title, body = "", buttons = []) {
  root.hidden = false;
  $("idcTitle").textContent = title;
  $("idcBody").innerHTML = body;
  $("idcSay").textContent = "";
  setButtons(buttons);
}
function setButtons(buttons) {
  const box = $("idcBtns");
  box.innerHTML = "";
  for (const [label, fn, primary] of buttons) {
    const b = document.createElement("button");
    b.className = primary ? "btn primary" : "btn";
    b.textContent = label;
    b.onclick = fn;
    box.appendChild(b);
  }
}
function hide() {
  stopGuard();
  stopCamera();
  root.hidden = true;
  busy = false;
  shownCheck = null;
}
function say(text, aloud = true) {
  $("idcSay").textContent = text;
  said.push(text);
  if (aloud) ctx.speak?.(text);
}
const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// ── moving? ───────────────────────────────────────────────────────────────
function phoneMoving() {
  const last = window.SaathiNative?.state?.last;
  const fresh = (window.SaathiNative?.state?.lastFixAt || 0) > Date.now() - 15000;
  return !!(last && fresh && (last.speed || 0) > MOVING_MS);
}
const moving = () => phoneMoving() || (view?.motion && !view.motion.safe && view.motion.why === "moving");

class Moving extends Error {}
let guard = null;
function startGuard() {
  stopGuard();
  guard = setInterval(() => {
    if (phoneMoving()) abort();
  }, 1000);
}
function stopGuard() {
  clearInterval(guard);
  guard = null;
}
let aborted = false;
function abort() {
  aborted = true;
  stopGuard();
  stopCamera();
  show(L().checkTitle, `<p>${escapeHtml(L().moving)}</p>`, []);
  setTimeout(() => {
    hide();
    aborted = false;
  }, 2500);
}

// ── camera ────────────────────────────────────────────────────────────────
async function openCamera() {
  $("idcCam").hidden = false;
  stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user", width: { ideal: 640 }, height: { ideal: 480 } }, audio: false });
  const v = $("idcVideo");
  v.srcObject = stream;
  await v.play().catch(() => {});
  await waitFor(() => v.videoWidth > 0, 4000);
}
function stopCamera() {
  if (stream) stream.getTracks().forEach((t) => t.stop());
  stream = null;
  const v = $("idcVideo");
  if (v) v.srcObject = null;
  $("idcCam").hidden = true;
}
function grab() {
  const v = $("idcVideo");
  const s = Math.min(1, 640 / Math.max(v.videoWidth, v.videoHeight));
  const c = document.createElement("canvas");
  c.width = Math.round(v.videoWidth * s);
  c.height = Math.round(v.videoHeight * s);
  c.getContext("2d").drawImage(v, 0, 0, c.width, c.height); // not mirrored: the server sees the real image
  return c.toDataURL("image/jpeg", 0.85).split(",")[1];
}
async function countdown(n) {
  for (let i = n; i > 0; i--) {
    if (aborted) throw new Moving();
    $("idcCount").textContent = i;
    await sleep(800);
  }
  $("idcCount").textContent = "";
  if (aborted) throw new Moving();
}

async function api(path, body) {
  const r = await fetch(`/api/identity${path}`, body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

// ── consent ───────────────────────────────────────────────────────────────
function offerConsent() {
  busy = true;
  const t = L();
  const lines = t.consentLines(view.driver).map((x) => (typeof x === "function" ? x(view.retention) : x));
  show(t.consentTitle, `<ul>${lines.map((x) => `<li>${escapeHtml(x)}</li>`).join("")}</ul>`, [
    [t.no, () => decideConsent(false)],
    [t.later, () => (local.set(LATER_KEY, String(Date.now())), hide())],
    [t.agree, () => decideConsent(true), true],
  ]);
}
async function decideConsent(ok) {
  try {
    view = await api(`/trucks/${truckId}/consent`, { accepted: ok, lang: ctx.lang() });
  } catch {
    return say(L().retry.error, false);
  }
  if (ok && view.enrolment === "none") return enrol();
  hide();
  renderMenu();
}

// ── enrolment ─────────────────────────────────────────────────────────────
async function enrol() {
  busy = true;
  aborted = false;
  const t = L();
  show(t.enrolTitle, `<p>${escapeHtml(t.enrolSub)}</p>`, [[t.later, () => (local.set(LATER_KEY, String(Date.now())), hide())], [t.start, runEnrol, true]]);
}
async function runEnrol() {
  const t = L();
  setButtons([]);
  try {
    await openCamera();
  } catch {
    return show(t.enrolTitle, `<p>${escapeHtml(t.noCamera)}</p>`, [[t.later, hide]]);
  }
  startGuard();
  const photos = [];
  try {
    for (const step of t.enrolSteps) {
      say(step, false);
      await countdown(3);
      photos.push(grab());
    }
  } catch (e) {
    if (e instanceof Moving) return;
    throw e;
  }
  stopGuard();
  stopCamera();
  say(t.sending, false);
  let out;
  try {
    out = await api(`/trucks/${truckId}/enrol`, { photos });
  } catch {
    out = { ok: false, reason: "error" };
  }
  if (out.ok) {
    show(t.enrolTitle, `<p>${escapeHtml(t.enrolDone)}</p>`, [["OK", hide, true]]);
    view.enrolment = "pending";
    renderMenu();
  } else {
    show(t.enrolTitle, `<p>${escapeHtml(t.retry[out.reason] || t.retry.error)}</p>`, [[t.later, hide], [t.tryAgain, runEnrol, true]]);
  }
}

// ── a check ───────────────────────────────────────────────────────────────
let shownCheck = null;
async function runCheck(p) {
  busy = true;
  aborted = false;
  shownCheck = p.id;
  const t = L();
  chime("info");
  show(t.checkTitle, "", p.can_snooze ? [[t.later, () => snooze(p)]] : []);
  say(t.checkSay);
  try {
    await openCamera();
  } catch {
    show(t.checkTitle, `<p>${escapeHtml(t.noCamera)}</p>`, [["OK", hide]]);
    return;
  }
  startGuard();
  for (;;) {
    let frames;
    try {
      say(t.lookStraight, false);
      await countdown(3);
      const a = grab();
      say(t.turn[p.challenge] || t.turn.left);
      await sleep(1800);
      if (aborted) throw new Moving();
      frames = [a, grab()];
    } catch (e) {
      if (e instanceof Moving) return;
      throw e;
    }
    say(t.sending, false);
    let out;
    try {
      out = await api(`/checks/${p.id}/photos`, { frames, speed_kmh: speedKmh(), ...where() });
    } catch {
      out = { ok: false, reason: "error" };
    }
    if (aborted) return;
    if (out.ok && out.done) {
      shownCheck = null;
      stopGuard();
      stopCamera();
      show(t.checkTitle, `<p class="idc-ok">✓ ${escapeHtml(t.thanks)}</p>`, []);
      say(t.thanks);
      setTimeout(hide, 2500);
      return;
    }
    if (!out.ok && out.reason === "moving") return abort();
    if (!out.ok && out.reason !== "error") return hide(); // closed on the server (missed, cancelled)
    say(t.retry[out.reason] || t.retry.error); // a retry: the camera stays open
    await sleep(1500);
  }
}
async function snooze(p) {
  try {
    await api(`/checks/${p.id}/snooze`, {});
  } catch {}
  hide();
}
function speedKmh() {
  const s = window.SaathiNative?.state?.last?.speed;
  return s == null ? view?.motion?.speed_kmh ?? null : Math.round(s * 3.6);
}
function where() {
  const l = window.SaathiNative?.state?.last;
  return l ? { lat: l.lat, lng: l.lng } : {};
}

// ── the menu row ──────────────────────────────────────────────────────────
const row = document.createElement("div");
row.className = "field idc-menu";
document.getElementById("drawer")?.appendChild(row);
function renderMenu() {
  if (!view?.enabled) return (row.hidden = true);
  row.hidden = false;
  const t = L();
  const state = t.menuState[view.consent] ?? t.menuState.null;
  const enrol = view.consent === "given" && view.enrolment !== "none" ? `<div class="small muted">${escapeHtml(view.enrolment === "approved" ? t.enrolApproved : t.enrolPending)}</div>` : "";
  row.innerHTML = `<b>${escapeHtml(t.menuRow)}</b> <span class="pill">${escapeHtml(state)}</span>${enrol}
    <div class="btnrow"><button class="btn" id="idcMenuBtn">${escapeHtml(view.consent === "given" ? t.menuStop : t.menuStart)}</button></div>`;
  $("idcMenuBtn").onclick = () => {
    if (view.consent === "given") return decideConsent(false);
    local.set(LATER_KEY, "");
    if (!moving()) offerConsent();
  };
}

// ── the loop ──────────────────────────────────────────────────────────────
async function poll() {
  let next = POLL_MS;
  try {
    view = await api(`/trucks/${truckId}`);
    renderMenu();
    if (view.enabled && !busy && !moving()) {
      const later = Number(local.get(LATER_KEY) || 0);
      const askAgain = Date.now() - later > 12 * 3600 * 1000;
      if (view.prompt) runCheck(view.prompt);
      else if (view.consent == null && askAgain && view.motion?.safe) offerConsent();
      else if (view.consent === "given" && view.enrolment === "none" && askAgain && view.motion?.safe) enrol();
    } else if (busy && !aborted && moving()) {
      abort(); // the truck moved off: close the camera at once
    } else if (busy && shownCheck && view.prompt?.id !== shownCheck && !aborted) {
      hide(); // the check was closed on the server (answered elsewhere, missed, or cancelled)
    }
    if (busy || view.waiting) next = POLL_FAST_MS;
  } catch {}
  setTimeout(poll, next);
}
poll();
window.__idcheck = { get view() { return view; }, poll, hide };

// ── helpers ───────────────────────────────────────────────────────────────
function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}
function waitFor(fn, ms = 15000) {
  return new Promise((resolve, reject) => {
    const t0 = Date.now();
    const tick = () => {
      const v = fn();
      if (v) return resolve(v);
      if (Date.now() - t0 > ms) return reject(new Error("timeout"));
      setTimeout(tick, 50);
    };
    tick();
  });
}
