"""The 24 words that open a safe copy. They are the key itself, written so that people can copy it onto paper: 32 random bytes and a check, 11 bits a word."""

import difflib
import hashlib
import re

from . import CheddarError

COUNT = 24


def write(key):
    """The words for a key of 32 bytes."""
    bits = int.from_bytes(key + _check(key), "big")
    return [WORDS[bits >> 11 * n & 2047] for n in reversed(range(COUNT))]


def read(said):
    """The key for the words as somebody typed them, in any case and with numbers or commas in between. Small slips are put right."""
    given = re.findall(r"[a-z]+", said.lower())
    if len(given) != COUNT:
        raise CheddarError(f"That has to be {COUNT} words, and these are {len(given)}.")
    words = []
    for n, word in enumerate(given):
        close = [word] if word in _AT else difflib.get_close_matches(word, WORDS, 1, 0.75)
        if not close:
            raise CheddarError(f"Word {n + 1} isn't one of mine: {word[:20]}.")
        words.append(close[0])
    bits = 0
    for word in words:
        bits = bits << 11 | _AT[word]
    whole = bits.to_bytes(33, "big")
    if _check(whole[:32]) != whole[32:]:
        raise CheddarError("Something in these words isn't right. Compare them with your paper, also the order.")
    return whole[:32]


def _check(key):
    return hashlib.sha256(b"cheddar" + key).digest()[:1]


# Ordinary short words, none of which becomes another one by a single slip of the pen, as far as that is possible. Their order must never change.
WORDS = """
about above absorb accent accept account acid acorn acrobat across act action actor address admiral adult advice afford after again agree ahead aim
airport alarm album alert alike allow almond almost alone alphabet also aluminum always amaze amber ambulance amount amuse anchor ancient angle animal
ankle answer antelope antenna anthem antique apart apple apricot april apron aquarium arch archer area arena armadillo armchair army around arrange
arrive arrow artichoke artist aside ask asleep asparagus aspen astronaut athlete atlas atom attic august aunt aurora author autumn avenue avocado
awake award away awning axis axle baby backpack bacon badge badger bag bagel baker balance balcony ballet balloon bamboo banana band bandage banjo
bank banner barber bargain barley barn barrel base basement basil basin basket battery beacon beam beard beaver become bed bedroom beef beetle before
begin behave behind belief belong below bench berry beside best between beyond bicycle bike bill bingo bird birth birthday biscuit bishop bison bitter
black blade blanket blaze blend blender blink blog blond bloom blossom blouse blueberry bluebird blur board boat bobsled body boil bolt bone bonfire
bonnet bonus book bookcase border borrow boss both bottle bottom bounce bouquet bowling box bracelet brain brake branch brass brave bread break
breakfast breath breeze brick bridge brief briefcase bright bring brisk broccoli bronze broom brother brown brush bubble bucket buckle budget buffalo
buffet bugle build bulb bulldozer bumper bundle bunny burger burst business busy butter butterfly button buzz cabaret cabbage cabin cabinet cable
cactus calcium calendar calf camel camera camp canal canary candle candy canoe canteen canvas canyon cape capital captain caramel caravan carbon card
cardboard cardinal career careful cargo carnival carol carpet carriage carrot carry cartoon carve cash cashew castle casual catalog catch catfish
cattle ceiling celebrate celery cellar cello cement center century ceramic cereal certain chain chalk chameleon champion chance channel chapel chapter
charcoal charge charm chart chase cheap check cheer cheese cheetah cherry chess chest chestnut chew chicken chief child chimney chin chipmunk
chocolate choice choir choose chop chord chorus cider cinema cinnamon circle circus citizen city claim clap clarinet class classic claw clean clear
clerk clever click cliff climate climb clinic cloak close closet cloth cloud clover clown club coach cobalt cobbler cocoa coconut code coffee cold
collect college color column comb comedy comet comfort comic common compass compose computer concert concrete condor confirm connect consider contact
contest continue control cookie copper copy coral cork corner correct cost costume cottage cotton couch cougar count counter country couple courage
course court cousin cow cowboy coyote crab cradle craft cranberry crane crater crawl crayon cream create creek crescent cricket crisp crocodile cross
crowd cruise crumb crunch crust crystal cube cucumber cuff culture cup cupboard curious curl current curtain curve cushion custard custom cute cycle
cylinder dad daffodil daily daisy damp dance dandelion dark dash data date daughter dawn decade december decide decimal decorate deep deer degree
delay deliver delta den denim dense dentist depend depth deputy desert design desk dessert detail detect detective device diagram dial diamond diary
dice diesel differ digital dimple dinner dinosaur dip direct dirt disc discover display distance divide dizzy doctor document dog doll dollar dolphin
domain dome dominant donate donkey donut door doorbell double dough doughnut dozen dragon dragonfly drama draw drawer dream dress drift driftwood
drill drink drive drizzle drop drum dry duck duet dune during duty dwarf dynamo eager eagle early earring earth easy echo eclipse edge edit editor
effort egg eggplant either elbow elder electric elegant element elephant elevator eleven elk else email emerald emotion emperor empire employ empty
emu enamel encore energy engine engineer enjoy enough enter entry envelope equal eraser errand escalator escape espresso estate evening event every
evidence exact example excite exercise exhibit exist exotic expand expert explain explore express extra eye eyebrow fabric face factory fade fairy
faith falafel falcon fall false family famous fan fancy fanfare farm farmer farther fashion faucet favorite feast feather feature february federal
feed feline fellow fence fern ferry festival festive fetch fever fiber fiction fiddle field fifteen fifty figure file film filter final find finger
finish firefly firework first fish fisherman fit flag flame flamingo flannel flash flavor fleet flex flight flip float flock floor florist flour
flower fluffy flute fly foam focus foil folder folk folklore foot football footprint forehead forest forever forget fortress forty forum forward
fossil found fountain fourteen foxglove fragile frame freckle free freeze french fresh friday fridge friend frog from front frost frozen fruit fudge
fuel funny fur furnace future gadget galaxy gallery gallon gallop game garage garden gardener gardenia garland garlic garment gas gather gauge gazelle
gear gecko gem general genius gentle genuine geology gesture geyser giant gift giggle ginger giraffe girl give glacier glad glance glass glider
glitter globe glory glue goal goldfish gondola good goose gorilla gospel gown grab grace grain grammar grand granite graph gravel gravity gravy great
green grid grill grip grocery ground group grove grow growth guard guess guide guitar gulf habit haircut hallway hammer hammock hamster handbag handle
handshake hang happen happy harbor hardware harmony harness harp harvest hatch hawk hay hazel hazelnut headline headphone healthy heart heather heavy
hedge hedgehog height helmet help herb heron hexagon hibiscus hidden high hinge hint hippo history hobby hockey holiday hollow honest honey honeycomb
hoof hope horizon horn horse horseshoe hospital hotel hour hover hub human humble humor hundred hungry hurry husband hybrid iceberg icicle icing icon
idea igloo iguana image imagine impact improve inch include indeed index indoor infant inform inn inner input insect inside inspire install instead
invent invite iris island issue item ivory ivy jacket jackpot jaguar jam january jasmine javelin jazz jeans jelly jellyfish jersey jet jewel jigsaw
job jockey join joke jolly journal journey judge juggle juice july jump jungle junior just kangaroo karate kayak keen kennel kettle key keyboard kick
kid kilogram king kingdom kiosk kitchen kite kitten kiwi knee knight knit knob knock koala label labor lacrosse ladder lady ladybug lagoon lamb
landmark lane language lantern laptop large laser last latte laugh laundry lava lavender lawyer leader leaflet leap learn leave lecture left leg
legend lemon lemonade length lens leopard lesson letter lettuce level liberty library license life lily limit linen lion liquid listen liter little
lively lizard llama loaf lobby lobster local locker lodge logic lonely long loop loose lottery lotus lounge love lucky luggage lunar lunch luxury lynx
lyric macaroni machine magazine magic magnet magnolia maid major make mammal mammoth manage mandarin mandolin mango manner mansion manual many map
maple marathon marble margin marigold marine market marmalade marry marsh mascot master material matter mattress maybe mayor meadow mean measure
mechanic medium meet melody melon member memory mention menu merit mermaid metal meteor meter method middle midnight might mild milkshake million
mimic mineral minor minus minute miracle mirror mitten mix mixture mobile model modern modest module moisture moment monday monkey month monument moon
more morning mosaic mother motion motor mountain mouse movie much mud muffin mulberry mule multiply muscle museum mushroom music mustache mustard
mutual myself mystery myth napkin narrator narrow nation native nature navy nearby neck necklace nectar needle neighbor nephew nerve network never
news newspaper next nickel niece nine nineteen noble nobody nod noise noodle normal north notable note notebook nothing notice novel november nugget
number nurse nut nutmeg nylon oak oasis oatmeal obelisk obey object oboe observe ocean octagon october octopus odd offer office often okay olive
omelet once onion online only open opera opinion option orange orbit orchard orchestra orchid order oregano organ origin ornament orphan ostrich other
outdoor outer outfit outside oval overcoat owl owner oxygen oyster pack package page paint painter pair pajamas palace palm pancake panda panel
panther pants papaya paper paprika parachute parade parasol parcel parent parrot parsley partner party pass passport pasta pastry path patient patio
patrol pattern pause pavement peace peacock peak peanut pearl pebble pecan pedal peel pelican pencil pendant penguin penny people pepper perfect
perform perfume periscope permit person phone photo phrase piano pickle picnic picture pie piece pigeon pillow pilot pineapple pink pinwheel pioneer
pistachio pitch pizza plain planet plank plaster plastic plate platinum platypus play player plaza please pleasure plenty plow plug plumber plush
pocket poem point polar pole polish polite pond pool popcorn poppy popular porcelain porch porridge port portrait possible postcard poster postman
potato pottery powder power practice praise prepare present pretty pretzel pride primary prince prism private prize problem process produce program
project promise proof propeller proper protect proud provide prune public pudding puddle puffin pull pulley pulse puma pumpkin pupil puppet puppy pure
purple purpose puzzle pyramid quail quality quantity quarter quartz queen quest question quick quicksand quiet quilt quiz quote rabbit raccoon racket
radar radiator radio radish railway rainbow raincoat raindrop raise raisin ranch random range rapid rare raspberry rather raven razor reach ready real
reason rebuild receipt receive recipe record rectangle recycle reduce refer reflect refresh region regular reindeer relax release relief remain
remember remind remote rent repair repeat replace reply report rescue reservoir resort result retreat return reveal review reward rhubarb rhythm
ribbon rich rinse ripe river riverbank road roast robin robot rock rodeo rose rosemary rotate rough route rowboat royal rubber ruby ruler run runner
runway rustic saddle safari safe saffron sailor salad salami salmon salon salt salute sample sandal sandwich sapphire sardine satin satisfy saturday
sauce saucer sausage savanna savings saw saxophone scale scallop scan scarecrow scarf scene scent schedule school science scientist scissors scooter
score scout scrap scrapbook screen screw script scroll sculpture seafood seahorse seashell season seat seaweed second secret section see select send
senior sense sentence september serene series serve service sesame settle seven seventy several shade shadow shallow shampoo shamrock shape shark shed
sheep shelf shelter sheriff shield shift shine ship shoe shorts shoulder shower shrimp shrub shuffle shut shutter shuttle shy sign signal silent silk
silly silver similar since single siren sister sixteen sixty size skate skeleton sketch ski skill skirt skyline sleeve slice slide slim slipper slope
small smart smile smoke smooth snack snail snake sneaker snow snowball snowflake snowman soap soccer social soda soft softly solar soldier solid solo
solution sombrero someone son soul sound source south space spaghetti spare sparrow spear special speech speed spell sphere spider spin spinach spiral
spirit splash split sponge spoon spot spotlight spray spread spring sprout spruce square squash squeeze squid squirrel stable stadium staff stage
stair stamp stand staple starfish start station statue stay steady steak steel stereo stew stick still stitch stocking stomach stone stool stop
stopwatch stork storm stove straight strange straw stream street stretch stripe strong studio study stuff style subject submarine subway success
sudden sugar suggest suit suitcase summer summit sunday sunflower sunrise sunset sunshine super supply support surf surface surprise swallow sweater
sweet swing switch swordfish symbol syrup system tablet tailor tale talent tangerine tapestry target taste taxi tea teach teacher teapot telegram
telescope tell temple tender tennis term termite terrace thank that theater theme then theory thick thimble thing third thirteen thirty this thistle
thread three throne through throw thumb thunder thursday ticket tidy tiger tight timber tire tissue title toast toaster today toe together tomato
tomorrow tongue tonight toolbox tooth topic torch tornado tortoise total tourist toward towel track tractor trade traffic trail transfer travel tray
treasure treat treehouse trek trend triangle tribe tricycle trim triplet triumph trolley trombone trophy tropical trouble trousers trout true trumpet
trunk trust truth tuesday tugboat tulip tumble tuna tundra tunnel turban turkey turn turnip turnstile turquoise turtle tutor tuxedo twelve twenty
twice twig twist two type typical ukulele umbrella uncle under unfold unicorn uniform union unique universe unlock until unusual upgrade upon upper
uptown urban use useful usher usual vacation vacuum valid valley value valve vanilla vapor various vault vegetable vehicle velvet vendor verse version
vessel veteran vibrant video view village vinegar vineyard violet violin visa visit vitamin vivid vocal voice volcano volume voyage vulture waffle
wagon waist waiter walk wallet walnut walrus waltz wander want wasp water waterfall waterway wave wax wealth weaver web wedding wednesday week weekend
weigh welcome whale wheat wheel where whisker whisper whistle white whole wide width willow win windmill window windsurf winter witness wizard wolf
wonder wooden woodland workbench workshop world worth wrap wreath wren wrist write xylophone yacht yeast yellow yes yesterday yodel yogurt young youth
zebra zeppelin zero zigzag zinc zipper zoom zucchini
""".split()
_AT = {word: n for n, word in enumerate(WORDS)}
