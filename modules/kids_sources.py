"""
Sections thématiques Enfant — listes officielles VÉRIFIÉES (CHANTIER 2).

Chaque identifiant IMDb a été RÉSOLU puis CONFIRMÉ sur IMDb réel par
tools/build_kids_lists.py (recherche de suggestion + fiche GraphQL + verdict
Enfant 12 ans + affiche). Aucun identifiant n'est supposé : régénérer le
module (python3 tools/build_kids_lists.py) revalide l'intégralité.

Le rendu final reste filtré par kids_gate.kid_pool_verdict + Common Sense
Media (le plus strict gagne) ; un identifiant qui ne correspondrait plus au
fragment attendu est AUTO-REJETÉ au moment du rendu (jamais rendu à l'écran).
"""

KIDS_PIXAR = [
    ("tt0114709", "toy story"),
    ("tt0120363", "toy story 2"),
    ("tt0120623", "bug's life"),
    ("tt0198781", "monsters, inc"),
    ("tt0266543", "finding nemo"),
    ("tt0317705", "incredibles"),
    ("tt0317219", "cars"),
    ("tt0382932", "ratatouille"),
    ("tt1049413", "up"),
    ("tt0910970", "wall-e"),
    ("tt0435761", "toy story 3"),
    ("tt1216475", "cars 2"),
    ("tt1217209", "brave"),
    ("tt1453405", "monsters university"),
    ("tt2096673", "inside out"),
    ("tt1979388", "good dinosaur"),
    ("tt2277860", "finding dory"),
    ("tt3606752", "cars 3"),
    ("tt2380307", "coco"),
    ("tt3606756", "incredibles 2"),
    ("tt1979376", "toy story 4"),
    ("tt7146812", "onward"),
    ("tt2948372", "soul"),
    ("tt12801262", "luca"),
    ("tt8097030", "turning red"),
    ("tt15789038", "elemental"),
    ("tt22022452", "inside out 2"),
]

KIDS_DISNEY = [
    ("tt0029583", "snow white"),
    ("tt0032910", "pinocchio"),
    ("tt0032455", "fantasia"),
    ("tt0033563", "dumbo"),
    ("tt0034492", "bambi"),
    ("tt0042332", "cinderella"),
    ("tt0043274", "alice in wonderland"),
    ("tt0046183", "peter pan"),
    ("tt0048280", "lady and the tramp"),
    ("tt0053285", "sleeping beauty"),
    ("tt0055254", "dalmatians"),
    ("tt0061852", "jungle book"),
    ("tt0097757", "little mermaid"),
    ("tt0101414", "beauty and the beast"),
    ("tt0103639", "aladdin"),
    ("tt0110357", "lion king"),
    ("tt0114148", "pocahontas"),
    ("tt0120762", "mulan"),
    ("tt0120855", "tarzan"),
    ("tt0120917", "emperor's new groove"),
    ("tt0275847", "lilo"),
    ("tt0328880", "brother bear"),
    ("tt0780521", "princess and the frog"),
    ("tt0398286", "tangled"),
    ("tt1772341", "wreck-it ralph"),
    ("tt2294629", "frozen"),
    ("tt2245084", "big hero 6"),
    ("tt2948356", "zootopia"),
    ("tt3521164", "moana"),
    ("tt5848272", "ralph breaks"),
    ("tt4520988", "frozen ii"),
    ("tt5109280", "raya"),
    ("tt2953050", "encanto"),
    ("tt10298840", "strange world"),
    ("tt11304740", "wish"),
]

KIDS_CARTOONS = [
    ("tt0206512", "spongebob"),
    ("tt1305826", "adventure time"),
    ("tt0760437", "ben 10"),
    ("tt0175058", "powerpuff"),
    ("tt0184111", "ed, edd"),
    ("tt0118360", "johnny bravo"),
    ("tt0063950", "scooby"),
    ("tt0306274", "scooby"),
    ("tt1726839", "looney tunes"),
    ("tt8543208", "looney tunes"),
    ("tt3559124", "tom and jerry"),
    ("tt0780438", "tom and jerry"),
    ("tt7678620", "bluey"),
    ("tt3121722", "paw patrol"),
    ("tt0426769", "peppa pig"),
    ("tt0169414", "arthur"),
    ("tt0086815", "thomas"),
    ("tt1865718", "gravity falls"),
    ("tt0852863", "phineas"),
    ("tt0417299", "avatar: the last airbender"),
    ("tt1695360", "korra"),
    ("tt0278866", "kim possible"),
    ("tt5531466", "ducktales"),
    ("tt8050740", "amphibia"),
    ("tt8050756", "owl house"),
    ("tt1942683", "gumball"),
    ("tt6965802", "ok k.o."),
    ("tt0784896", "mickey mouse clubhouse"),
    ("tt1751105", "my little pony"),
    ("tt0115200", "hey arnold"),
    ("tt0101188", "rugrats"),
    ("tt0081933", "smurfs"),
    ("tt0094469", "garfield and friends"),
    ("tt0105941", "animaniacs"),
    ("tt0235917", "dora the explorer"),
]

SECTIONS = {
    "kids_pixar": KIDS_PIXAR,
    "kids_disney": KIDS_DISNEY,
    "kids_cartoons": KIDS_CARTOONS,
}
