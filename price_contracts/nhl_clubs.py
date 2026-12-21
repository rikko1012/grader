"""NHL club identities and source abbreviations."""
# Official club identity for ordered NHL fixtures. A nickname-only schedule
# must still agree on ID, primary abbreviation and nickname, and the book
# must supply the matching full title. Changing opponents does not change
# an already verified player spelling. No team aliases apply globally.
# https://api.nhle.com/stats/rest/en/team, checked 2026-12-17.
_NHL_CLUBS = {
    'NJD': ('1', 'NJD', 'Devils', 'New Jersey Devils'),
    'NYI': ('2', 'NYI', 'Islanders', 'New York Islanders'),
    'NYR': ('3', 'NYR', 'Rangers', 'New York Rangers'),
    'PHI': ('4', 'PHI', 'Flyers', 'Philadelphia Flyers'),
    'PIT': ('5', 'PIT', 'Penguins', 'Pittsburgh Penguins'),
    'BOS': ('6', 'BOS', 'Bruins', 'Boston Bruins'),
    'BUF': ('7', 'BUF', 'Sabres', 'Buffalo Sabres'),
    'MTL': ('8', 'MTL', 'Canadiens', 'Montréal Canadiens'),
    'OTT': ('9', 'OTT', 'Senators', 'Ottawa Senators'),
    'TOR': ('10', 'TOR', 'Maple Leafs', 'Toronto Maple Leafs'),
    'CAR': ('12', 'CAR', 'Hurricanes', 'Carolina Hurricanes'),
    'FLA': ('13', 'FLA', 'Panthers', 'Florida Panthers'),
    'TBL': ('14', 'TBL', 'Lightning', 'Tampa Bay Lightning'),
    'WSH': ('15', 'WSH', 'Capitals', 'Washington Capitals'),
    'CHI': ('16', 'CHI', 'Blackhawks', 'Chicago Blackhawks'),
    'DET': ('17', 'DET', 'Red Wings', 'Detroit Red Wings'),
    'NSH': ('18', 'NSH', 'Predators', 'Nashville Predators'),
    'STL': ('19', 'STL', 'Blues', 'St. Louis Blues'),
    'CGY': ('20', 'CGY', 'Flames', 'Calgary Flames'),
    'COL': ('21', 'COL', 'Avalanche', 'Colorado Avalanche'),
    'EDM': ('22', 'EDM', 'Oilers', 'Edmonton Oilers'),
    'VAN': ('23', 'VAN', 'Canucks', 'Vancouver Canucks'),
    'ANA': ('24', 'ANA', 'Ducks', 'Anaheim Ducks'),
    'DAL': ('25', 'DAL', 'Stars', 'Dallas Stars'),
    'LAK': ('26', 'LAK', 'Kings', 'Los Angeles Kings'),
    'SJS': ('28', 'SJS', 'Sharks', 'San Jose Sharks'),
    'CBJ': ('29', 'CBJ', 'Blue Jackets', 'Columbus Blue Jackets'),
    'MIN': ('30', 'MIN', 'Wild', 'Minnesota Wild'),
    'WPG': ('52', 'WPG', 'Jets', 'Winnipeg Jets'),
    'VGK': ('54', 'VGK', 'Golden Knights', 'Vegas Golden Knights'),
    'SEA': ('55', 'SEA', 'Kraken', 'Seattle Kraken'),
    'UTA': ('68', 'UTA', 'Mammoth', 'Utah Mammoth'),
}
_NHL_SHORT = {"NJD": "NJ", "TBL": "TB", "LAK": "LA", "SJS": "SJ"}
